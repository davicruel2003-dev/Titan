"""GBM e redes pequenas. O early-stop é cronológico, dentro do treino."""

from __future__ import annotations

import numpy as np

GBM_PARAMS = dict(
    max_iter=40,
    max_depth=3,
    learning_rate=0.05,
    min_samples_leaf=40,
    l2_regularization=1.0,
    early_stopping=False,
    random_state=0,
)


def fit_gbm(x: np.ndarray, y: np.ndarray):
    from sklearn.ensemble import HistGradientBoostingClassifier

    model = HistGradientBoostingClassifier(**GBM_PARAMS)
    model.fit(x, y.astype(int))
    return model


def predict_gbm(model, x: np.ndarray) -> np.ndarray:
    proba = model.predict_proba(x)
    classes = list(model.classes_)
    if 1 not in classes:
        return np.zeros(len(x))
    return proba[:, classes.index(1)]


def _torch():
    import torch

    torch.set_num_threads(4)
    return torch


def build_net(spec: dict, n_feat: int):
    torch = _torch()
    nn = torch.nn

    class CausalConv(nn.Module):
        def __init__(self, cin, cout, kernel):
            super().__init__()
            self.pad = kernel - 1
            self.conv = nn.Conv1d(cin, cout, kernel)

        def forward(self, x):
            return self.conv(nn.functional.pad(x, (self.pad, 0)))

    if spec["arch"] == "tcn":
        channels = int(spec["channels"])
        kernel = int(spec["kernel"])
        layers = int(spec["layers"])
        dropout = float(spec["dropout"])

        class TCN(nn.Module):
            def __init__(self):
                super().__init__()
                blocks = []
                cin = n_feat
                for _ in range(layers):
                    blocks.append(nn.Sequential(CausalConv(cin, channels, kernel), nn.ReLU(), nn.Dropout(dropout)))
                    cin = channels
                self.blocks = nn.Sequential(*blocks)
                self.head = nn.Linear(channels, 1)

            def forward(self, x):
                h = self.blocks(x.transpose(1, 2))
                return self.head(h[:, :, -1]).squeeze(-1)

        return TCN()

    if spec["arch"] == "lstm":
        hidden = int(spec["hidden"])
        layers = int(spec["layers"])
        dropout = float(spec["dropout"])

        class LSTMNet(nn.Module):
            def __init__(self):
                super().__init__()
                self.lstm = nn.LSTM(
                    n_feat,
                    hidden,
                    num_layers=layers,
                    batch_first=True,
                    dropout=dropout if layers > 1 else 0.0,
                )
                self.drop = nn.Dropout(dropout)
                self.head = nn.Linear(hidden, 1)

            def forward(self, x):
                out, _ = self.lstm(x)
                return self.head(self.drop(out[:, -1, :])).squeeze(-1)

        return LSTMNet()

    d_model = int(spec["d_model"])
    heads = int(spec["heads"])
    layers = int(spec["layers"])
    dropout = float(spec["dropout"])

    class TrNet(nn.Module):
        def __init__(self):
            super().__init__()
            self.proj = nn.Linear(n_feat, d_model)
            layer = nn.TransformerEncoderLayer(
                d_model, heads, dim_feedforward=d_model * 2, dropout=dropout, batch_first=True, activation="gelu"
            )
            self.enc = nn.TransformerEncoder(layer, layers)
            self.head = nn.Linear(d_model, 1)

        def forward(self, x):
            h = self.proj(x)
            t = h.size(1)
            mask = torch.triu(torch.ones(t, t, device=h.device, dtype=torch.bool), diagonal=1)
            h = self.enc(h, mask=mask)
            return self.head(h[:, -1, :]).squeeze(-1)

    return TrNet()


def _windows(features: np.ndarray, idx: np.ndarray, seq: int) -> np.ndarray:
    out = np.zeros((len(idx), seq, features.shape[1]), dtype=np.float32)
    for i, end in enumerate(idx):
        out[i] = features[end - seq + 1 : end + 1]
    return out


def train_neural(spec: dict, features: np.ndarray, y: np.ndarray, train_idx: np.ndarray, seed: int = 0) -> dict:
    torch = _torch()
    torch.manual_seed(seed)
    seq = int(spec["seq_len"])
    order = np.array(sorted(int(i) for i in train_idx if i >= seq - 1 and np.isfinite(y[i])))
    if len(order) < 80:
        return {"ok": False, "reason": "amostra neural insuficiente"}
    cut = max(seq, int(len(order) * 0.85))
    fit_idx = order[:cut]
    val_idx = order[cut:]
    if len(val_idx) < 10:
        return {"ok": False, "reason": "validação interna insuficiente"}
    x_fit = _windows(features, fit_idx, seq)
    y_fit = y[fit_idx].astype(np.float32)
    x_val = _windows(features, val_idx, seq)
    y_val = y[val_idx].astype(np.float32)
    if len(np.unique(y_fit)) < 2:
        return {"ok": False, "reason": "uma classe só"}
    model = build_net(spec, features.shape[1])
    opt = torch.optim.Adam(model.parameters(), lr=float(spec["lr"]), weight_decay=1e-4)
    loss_fn = torch.nn.BCEWithLogitsLoss()
    best_state = None
    best_loss = 1e9
    patience = 0
    bs = 256
    for _epoch in range(int(spec["epochs"])):
        model.train()
        perm = np.random.default_rng(seed + _epoch).permutation(len(x_fit))
        for start in range(0, len(x_fit), bs):
            batch = perm[start : start + bs]
            xb = torch.from_numpy(x_fit[batch])
            yb = torch.from_numpy(y_fit[batch])
            opt.zero_grad()
            loss = loss_fn(model(xb), yb)
            loss.backward()
            opt.step()
        model.eval()
        with torch.no_grad():
            vloss = float(loss_fn(model(torch.from_numpy(x_val)), torch.from_numpy(y_val)))
        if vloss < best_loss - 1e-4:
            best_loss = vloss
            best_state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
            patience = 0
        else:
            patience += 1
            if patience >= 2:
                break
    if best_state is None:
        return {"ok": False, "reason": "treino sem estado"}
    model.load_state_dict(best_state)
    return {"ok": True, "state": best_state, "spec": spec, "n_feat": features.shape[1], "val_loss": best_loss}


def predict_neural(bundle: dict, features: np.ndarray, idx: np.ndarray) -> np.ndarray:
    torch = _torch()
    if not bundle.get("ok"):
        return np.full(len(idx), np.nan)
    seq = int(bundle["spec"]["seq_len"])
    model = build_net(bundle["spec"], bundle["n_feat"])
    model.load_state_dict(bundle["state"])
    model.eval()
    out = np.full(len(idx), np.nan)
    valid = []
    positions = []
    for i, end in enumerate(idx):
        end = int(end)
        if end >= seq - 1 and np.isfinite(features[end]).all():
            valid.append(end)
            positions.append(i)
    if not valid:
        return out
    windows = _windows(features, np.array(valid), seq)
    with torch.no_grad():
        logits = model(torch.from_numpy(windows))
        prob = torch.sigmoid(logits).numpy()
    out[np.array(positions)] = prob
    return out


def brier(prob: np.ndarray, y: np.ndarray) -> float:
    mask = np.isfinite(prob) & np.isfinite(y)
    if mask.sum() == 0:
        return 1.0
    return float(np.mean((prob[mask] - y[mask]) ** 2))
