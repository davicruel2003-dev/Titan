"""Suíte de Homologação Isolada do Motor de Execução (14 Cenários + Travas de Produção).

SIMULATION_HOMOLOGATION_ONLY:
- Usa exclusivamente o HomologationSimulatorAdapter determinístico em banco SQLite WAL isolado (tmp_path).
- Nenhuma corretora conectada, zero ordens reais, zero dinheiro real.
- Preserva integralmente REAL_ORDERS=0, LIVE_EXECUTION=DISABLED e DECISION=AGUARDAR.
"""

from __future__ import annotations

import base64
import concurrent.futures
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.execution_engine import (
    DECISION,
    HOLDOUT,
    LIVE_BROKER_CONNECTION_ENABLED,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION,
    MARTINGALE,
    PAID_MANDATORY_DEPENDENCY,
    PERMANENT_EXECUTION_LOCKS,
    REAL_ORDERS,
    SYNTHETIC_DATA,
    XGLOBAL_DEPENDENCY_ENABLED,
    BlockedLiveAdapter,
    ExecutionEngine,
    ExecutionMode,
    ExecutionRequest,
    HomologationSimulatorAdapter,
    IdempotencyConflictError,
    InvalidStateTransitionError,
    LiveExecutionBlockedError,
    OperationState,
    RequestIntegrityError,
    assert_valid_transition,
)
from app.main import build_app
from app.store import Store

SIMULATION_HOMOLOGATION_ONLY = True


def _req(key: str, *, stake: float = 10.0, direction: str = "CALL", **kwargs) -> ExecutionRequest:
    return ExecutionRequest(
        idempotency_key=key,
        symbol=kwargs.pop("symbol", "EURUSD.OTC"),
        direction=direction,
        stake=stake,
        timeframe=kwargs.pop("timeframe", "1m"),
        decision_id=kwargs.pop("decision_id", f"dec_{key}"),
        **kwargs,
    )


def _sim_engine(tmp_path: Path, *, adapter: HomologationSimulatorAdapter | None = None) -> tuple[ExecutionEngine, HomologationSimulatorAdapter]:
    sim = adapter or HomologationSimulatorAdapter()
    eng = ExecutionEngine(
        tmp_path / "homologation_exec.db",
        mode=ExecutionMode.HOMOLOGATION_SIMULATOR,
        adapter=sim,
    )
    return eng, sim


def test_01_operation_request_full_lifecycle(tmp_path: Path):
    """Cenário 1: Solicitação de operação (CREATED -> VALIDATED -> SUBMITTED -> ACKNOWLEDGED -> SETTLED)."""
    eng, sim = _sim_engine(tmp_path)
    res = eng.execute(_req("k_01"))
    assert not res.replayed
    assert not res.blocked
    assert res.operation.state == OperationState.SETTLED
    assert res.operation.is_simulated is True
    assert res.operation.external_ref == f"sim_ref_{res.operation.operation_id}"
    assert sim.submit_call_count == 1
    assert eng.verify_event_chain_integrity()["valid"] is True


def test_02_replay_same_request_is_strictly_idempotent(tmp_path: Path):
    """Cenário 2: Repetição da mesma solicitação retorna o mesmo registro sem reenviar ao adaptador."""
    eng, sim = _sim_engine(tmp_path)
    req = _req("k_02", stake=15.0)
    first = eng.execute(req)
    second = eng.execute(req)

    assert second.replayed is True
    assert second.operation.operation_id == first.operation.operation_id
    assert second.operation.state == OperationState.SETTLED
    assert sim.submit_call_count == 1
    assert sim.calls_by_key["k_02"] == 1


def test_03_duplicate_key_with_divergent_payload_raises_conflict(tmp_path: Path):
    """Cenário 3: Tentativa de duplicidade com mesma chave e payload alterado é bloqueada e auditada."""
    eng, sim = _sim_engine(tmp_path)
    eng.execute(_req("k_03", stake=10.0, direction="CALL"))

    with pytest.raises(IdempotencyConflictError):
        eng.execute(_req("k_03", stake=25.0, direction="PUT"))

    assert sim.submit_call_count == 1
    chain = eng.verify_event_chain_integrity()
    assert chain["valid"] is True


def test_04_timeout_handling(tmp_path: Path):
    """Cenário 4: Controle de timeout transiciona de forma segura para TIMED_OUT."""
    eng, sim = _sim_engine(tmp_path)
    sim.script_key("k_04_timeout", "timeout")
    res = eng.execute(_req("k_04_timeout", timeout_seconds=1.5))

    assert res.operation.state == OperationState.TIMED_OUT
    assert res.operation.error_code == "ADAPTER_TIMEOUT"
    assert eng.verify_event_chain_integrity()["valid"] is True


def test_05_communication_failure(tmp_path: Path):
    """Cenário 5: Falha de comunicação com o adaptador transiciona para FAILED com código sanitizado."""
    eng, sim = _sim_engine(tmp_path)
    sim.script_key("k_05_comm", "comm_error")
    res = eng.execute(_req("k_05_comm"))

    assert res.operation.state == OperationState.FAILED
    assert res.operation.error_code == "COMMUNICATION_FAILURE"


def test_06_invalid_malformed_adapter_response(tmp_path: Path):
    """Cenário 6: Resposta inválida/malformada do adaptador é rejeitada com FAILED."""
    eng, sim = _sim_engine(tmp_path)
    sim.script_key("k_06_bad", "invalid_response")
    res = eng.execute(_req("k_06_bad"))

    assert res.operation.state == OperationState.FAILED
    assert res.operation.error_code == "INVALID_ADAPTER_RESPONSE"


def test_07_reconciliation_match_and_mismatch_auto_lock(tmp_path: Path):
    """Cenário 7: Reconciliação consistente avança estado; divergência aciona kill switch automático."""
    eng, sim = _sim_engine(tmp_path)

    # 7a. Consistente: ACKNOWLEDGED -> reconcilia para SETTLED
    sim.script_key("k_07_ok", "settle_on_reconcile")
    res_ok = eng.execute(_req("k_07_ok"))
    assert res_ok.operation.state == OperationState.ACKNOWLEDGED
    rec_ok = eng.reconcile_operation(res_ok.operation.operation_id)
    assert rec_ok.matched is True
    assert rec_ok.new_state == OperationState.SETTLED
    assert rec_ok.kill_switch_triggered is False

    # 7b. Divergente: ACKNOWLEDGED local vs UNKNOWN externo -> RECONCILIATION_MISMATCH + kill switch
    sim.script_key("k_07_bad", "reconcile_mismatch")
    res_bad = eng.execute(_req("k_07_bad"))
    assert res_bad.operation.state == OperationState.ACKNOWLEDGED
    rec_bad = eng.reconcile_operation(res_bad.operation.operation_id)
    assert rec_bad.matched is False
    assert rec_bad.new_state == OperationState.RECONCILIATION_MISMATCH
    assert rec_bad.kill_switch_triggered is True

    ctrl = eng.get_control_state()
    assert ctrl["kill_switch_active"] is True
    assert ctrl["reconciliation_mismatch"] is True


def test_08_restart_mid_operation_recovery(tmp_path: Path):
    """Cenário 8: Reinicialização durante operação em voo recupera estado deterministicamente."""
    db_path = tmp_path / "restart_exec.db"
    sim = HomologationSimulatorAdapter()
    sim.script_key("k_08_inflight", "settle_on_reconcile")

    eng1 = ExecutionEngine(db_path, mode=ExecutionMode.HOMOLOGATION_SIMULATOR, adapter=sim)
    res = eng1.execute(_req("k_08_inflight"))
    assert res.operation.state == OperationState.ACKNOWLEDGED

    # Simula reinicialização: nova instância apontando para o mesmo SQLite WAL e mesmo estado externo
    eng2 = ExecutionEngine(db_path, mode=ExecutionMode.HOMOLOGATION_SIMULATOR, adapter=sim)
    recovered = eng2.recover_in_flight_operations()
    assert len(recovered) == 1
    assert recovered[0].operation_id == res.operation.operation_id
    assert recovered[0].matched is True
    assert recovered[0].new_state == OperationState.SETTLED
    assert eng2.get_operation(res.operation.operation_id).state == OperationState.SETTLED


def test_09_state_recovery_and_kill_switch_persistence_across_restart(tmp_path: Path):
    """Cenário 9: Recuperação de estado persistido e kill switch sobrevivem ao restart."""
    db_path = tmp_path / "persist_exec.db"
    eng1 = ExecutionEngine(db_path, mode=ExecutionMode.HOMOLOGATION_SIMULATOR)
    eng1.execute(_req("k_09_settled"))
    eng1.trigger_kill_switch("EMERGENCY_TEST_PERSISTENCE", triggered_by="qa_homologation")

    eng2 = ExecutionEngine(db_path, mode=ExecutionMode.HOMOLOGATION_SIMULATOR)
    status = eng2.get_operational_status()
    assert status["kill_switch_active"] is True
    assert status["kill_switch_reason"] == "EMERGENCY_TEST_PERSISTENCE"
    assert status["total_operations"] == 1
    assert status["event_chain_valid"] is True


def test_10_concurrency_multithreaded_sqlite_wal(tmp_path: Path):
    """Cenário 10: Controle de concorrência (24 threads com chaves únicas e repetidas sobre SQLite WAL)."""
    eng, sim = _sim_engine(tmp_path)

    # 12 chaves únicas, cada uma submetida 2 vezes concorrentemente (24 chamadas totais)
    keys = [f"k_10_conc_{i}" for i in range(12)] * 2

    def worker(k: str):
        return eng.execute(_req(k, stake=5.0))

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(worker, keys))

    assert len(results) == 24
    replayed_count = sum(1 for r in results if r.replayed)
    fresh_count = sum(1 for r in results if not r.replayed)
    assert fresh_count == 12
    assert replayed_count == 12
    assert sim.submit_call_count == 12
    assert eng.verify_event_chain_integrity()["valid"] is True


def test_11_kill_switch_activation_and_audit(tmp_path: Path):
    """Cenário 11: Acionamento do kill switch global persiste e gera evento imutável."""
    eng, _ = _sim_engine(tmp_path)
    ctrl = eng.trigger_kill_switch("MANUAL_EMERGENCY_STOP", triggered_by="operator_test")
    assert ctrl["kill_switch_active"] is True
    assert ctrl["kill_switch_reason"] == "MANUAL_EMERGENCY_STOP"
    assert eng.verify_event_chain_integrity()["valid"] is True


def test_12_blocking_new_operations_after_emergency_until_audited_reset(tmp_path: Path):
    """Cenário 12: Bloqueio de novas operações após emergência até reset auditado."""
    eng, sim = _sim_engine(tmp_path)
    eng.trigger_kill_switch("POST_EMERGENCY_LOCK", triggered_by="operator_test")

    res_blocked = eng.execute(_req("k_12_after_emergency"))
    assert res_blocked.blocked is True
    assert res_blocked.operation.state == OperationState.BLOCKED_BY_KILL_SWITCH
    assert sim.submit_call_count == 0

    with pytest.raises(ValueError):
        eng.reset_kill_switch("   ")

    eng.reset_kill_switch("Auditado e liberado em ambiente de homologação isolado.")
    res_after_reset = eng.execute(_req("k_12_after_reset"))
    assert res_after_reset.operation.state == OperationState.SETTLED
    assert sim.submit_call_count == 1


def test_13_audit_event_immutability_and_tamper_detection(tmp_path: Path):
    """Cenário 13: Integridade dos registros (triggers anti-UPDATE/DELETE + detecção de adulteração)."""
    eng, _ = _sim_engine(tmp_path)
    eng.execute(_req("k_13_audit"))
    assert eng.verify_event_chain_integrity()["valid"] is True

    # Triggers SQLite bloqueiam UPDATE e DELETE diretamente no banco
    conn = sqlite3.connect(str(eng.db_path))
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE execution_events SET event_type = 'TAMPERED' WHERE seq = 1")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM execution_events WHERE seq = 1")

        # Mesmo que um invasor remova o trigger e altere a linha, verify_event_chain_integrity detecta!
        conn.execute("DROP TRIGGER trg_execution_events_no_update")
        conn.execute("UPDATE execution_events SET event_type = 'TAMPERED' WHERE seq = 1")
        conn.commit()
    finally:
        conn.close()

    broken = eng.verify_event_chain_integrity()
    assert broken["valid"] is False
    assert broken["broken_at_seq"] == 1
    assert broken["reason"] == "event_sha256_mismatch"


def test_14_recovery_after_db_failure_and_corrupt_backup_rejection(tmp_path: Path):
    """Cenário 14: Recuperação após falha de banco e rejeição de backup corrompido."""
    eng, _ = _sim_engine(tmp_path)
    first = eng.execute(_req("k_14_before_backup"))
    backup_file = tmp_path / "exec_backup.sqlite3"
    meta = eng.export_backup(backup_file)
    assert meta["ok"] is True
    assert meta["integrity"] == "ok"
    assert len(meta["sha256"]) == 64

    # Backup corrompido deve ser rejeitado sem destruir o banco atual
    corrupt_file = tmp_path / "corrupt.sqlite3"
    corrupt_file.write_bytes(b"NOT_A_VALID_SQLITE_DATABASE_PAYLOAD_123456")
    with pytest.raises(sqlite3.DatabaseError):
        eng.restore_backup(corrupt_file)
    assert eng.get_operation(first.operation.operation_id) is not None

    # Simula corrupção do banco principal e restaura do backup íntegro
    eng.db_path.write_bytes(b"CORRUPTED_PRIMARY_DB")
    restored = eng.restore_backup(backup_file)
    assert restored["ok"] is True
    assert restored["event_chain"]["valid"] is True
    assert eng.get_operation(first.operation.operation_id).state == OperationState.SETTLED


def test_15_risk_limits_state_machine_and_production_hard_locks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Valida limites de risco, máquina de estados, bloqueio em produção e proteção de /api/engine/status."""
    # 1. Travas permanentes inalteradas
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert LIVE_BROKER_CONNECTION_ENABLED is False
    assert LIVE_COLLECTION_ENABLED is False
    assert XGLOBAL_DEPENDENCY_ENABLED is False
    assert PAID_MANDATORY_DEPENDENCY is False
    assert HOLDOUT == "FROZEN_AND_UNTOUCHED"
    assert SYNTHETIC_DATA == "PROHIBITED"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"
    assert DECISION == "AGUARDAR"

    # 2. Máquina de estados rejeita transições inválidas
    with pytest.raises(InvalidStateTransitionError):
        assert_valid_transition(OperationState.CREATED, OperationState.SETTLED)
    with pytest.raises(InvalidStateTransitionError):
        assert_valid_transition(OperationState.SETTLED, OperationState.SUBMITTED)

    # 3. Limites de risco: martingale > 1.0, stake > cap, previsão experimental bloqueados
    eng_sim, _ = _sim_engine(tmp_path)
    with pytest.raises(RequestIntegrityError):
        eng_sim.execute(_req("k_risk_martingale", martingale_multiplier=2.0))
    with pytest.raises(RequestIntegrityError):
        eng_sim.execute(_req("k_risk_exposure", stake=150.0, max_exposure_cap=100.0))
    with pytest.raises(RequestIntegrityError):
        eng_sim.execute(_req("k_risk_experimental", is_experimental_prediction=True))

    # 4. Modo BLOCKED_PRODUCTION recusa qualquer envio real
    prod_eng = ExecutionEngine(tmp_path / "prod_exec.db", mode=ExecutionMode.BLOCKED_PRODUCTION)
    assert isinstance(prod_eng.adapter, BlockedLiveAdapter)
    with pytest.raises(LiveExecutionBlockedError):
        prod_eng.execute(_req("k_prod_blocked"))
    prod_status = prod_eng.get_operational_status()
    assert prod_status["execution_blocked"] is True
    assert prod_status["mode"] == "BLOCKED_PRODUCTION"
    assert prod_status["permanent_locks"] == PERMANENT_EXECUTION_LOCKS

    # 5. API /api/engine/status e /api/ops-diagnostics protegidos pelo PasswordGate
    monkeypatch.setenv("APP_PASSWORD", "test-exec-gate-pass")
    store = Store(tmp_path / "api_titan.db")
    app = build_app(store=store)
    client = TestClient(app)

    assert client.get("/api/engine/status").status_code == 401
    basic = base64.b64encode(b"titan:test-exec-gate-pass").decode("ascii")
    auth_headers = {"Authorization": f"Basic {basic}"}
    r_auth = client.get("/api/engine/status", headers=auth_headers)
    assert r_auth.status_code == 200
    body = r_auth.json()
    assert body["system_available"] is True
    assert body["execution_blocked"] is True
    assert body["homologation_ready"] is True
    assert body["simulated_operation_only"] is True
    assert body["broker_connected"] is False
    assert body["permanent_locks"]["REAL_ORDERS"] == 0
    assert body["permanent_locks"]["DECISION"] == "AGUARDAR"

    r_ops = client.get("/api/ops-diagnostics", headers=auth_headers)
    assert r_ops.status_code == 200
    assert r_ops.json()["execution_engine"]["execution_blocked"] is True
