package com.titan.companion.core

import kotlin.math.round

data class UiTextNode(
    val text: String,
    val bounds: ButtonBox? = null
)

data class ParsedScreenSnapshot(
    val accountMode: AccountMode,
    val activeAsset: String?,
    val balanceText: String?,
    val balanceValue: Double?,
    val balanceCurrency: String,
    val marketClosed: Boolean,
    val countdownSeconds: Int?,
    val visibleErrors: List<String>,
    val livePrice: Double? = null,
    val livePriceRaw: String? = null,
    val livePriceY: Double? = null,
    val detectedButtons: Map<String, ButtonBox>,
    val visibleTexts: List<String>
)

object ScreenTreeParser {
    private val LIVE_PRICE_REGEX = Regex("^\\s*(\\d{1,7}\\.\\d{2,6})\\s*$")
    private val REAL_REGEX = Regex("\\b(CONTA\\s+REAL|REAL\\s+ACCOUNT|SALDO\\s+REAL|LIVE\\s+ACCOUNT|CONTA\\s+LIVE|REAL|LIVE)\\b", RegexOption.IGNORE_CASE)
    private val DEMO_REGEX = Regex("\\b(CONTA\\s+DEMO|DEMO\\s+ACCOUNT|SALDO\\s+DEMO|PRACTICE|CONTA\\s+TREINO|DEMO)\\b", RegexOption.IGNORE_CASE)
    private val CLOSED_REGEX = Regex("\\b(MERCADO\\s+FECHADO|MARKET\\s+CLOSED|FECHADO|CLOSED|INDISPON[ÍI]VEL)\\b", RegexOption.IGNORE_CASE)
    private val CURRENCY_REGEX = Regex("(R\\$|US\\$|\\$)\\s*[0-9][0-9.,]*", RegexOption.IGNORE_CASE)
    private val COUNTDOWN_REGEX = Regex("\\b(\\d{1,2}):([0-5]\\d)\\b")

    private val ERROR_PATTERNS: List<Pair<String, Regex>> = listOf(
        "SALDO_INSUFICIENTE" to Regex("\\b(saldo\\s+insuficiente|insufficient\\s+balance|fundos\\s+insuficientes)\\b", RegexOption.IGNORE_CASE),
        "DESCONECTADO" to Regex("\\b(desconectado|sem\\s+conex[ãa]o|connection\\s+lost|offline|reconectando)\\b", RegexOption.IGNORE_CASE),
        "MERCADO_FECHADO" to Regex("\\b(mercado\\s+fechado|market\\s+closed)\\b", RegexOption.IGNORE_CASE),
        "ERRO_GENERICO" to Regex("\\b(erro|error|falha\\s+na\\s+ordem|order\\s+failed)\\b", RegexOption.IGNORE_CASE)
    )

    private val BUY_REGEX = Regex("\\b(COMPRAR|COMPRA|BUY|CALL|ACIMA|UP|ALTA)\\b", RegexOption.IGNORE_CASE)
    private val SELL_REGEX = Regex("\\b(VENDER|VENDA|SELL|PUT|ABAIXO|DOWN|BAIXA)\\b", RegexOption.IGNORE_CASE)
    private val STAKE_REGEX = Regex("\\b(VALOR|INVESTIMENTO|AMOUNT|STAKE|ENTRADA)\\b", RegexOption.IGNORE_CASE)
    private val TIMEFRAME_REGEX = Regex("\\b(1M|5M|15M|1H|M1|M5|M15|TEMPO|EXPIRA[ÇC][ÃA]O|TIMEFRAME)\\b", RegexOption.IGNORE_CASE)

    fun computeTickDelta(previousPrice: Double?, currentPrice: Double?): Double? {
        if (previousPrice == null || currentPrice == null) return null
        return round((currentPrice - previousPrice) * 1_000_000.0) / 1_000_000.0
    }

    fun parseBalance(text: String?): Pair<Double?, String> {
        if (text.isNullOrBlank()) return Pair(null, "UNKNOWN")
        val upper = text.uppercase()
        val currency = when {
            upper.contains("R$") || upper.contains("BRL") || upper.contains("REAIS") -> "BRL"
            upper.contains("US$") || upper.contains("USD") || upper.contains("$") -> "USD"
            else -> "UNKNOWN"
        }
        var cleaned = text.replace(Regex("[^0-9,.-]"), "")
        if (cleaned.isBlank()) return Pair(null, currency)
        if (cleaned.contains(",") && cleaned.contains(".")) {
            cleaned = if (cleaned.lastIndexOf(",") > cleaned.lastIndexOf(".")) {
                cleaned.replace(".", "").replace(",", ".")
            } else {
                cleaned.replace(",", "")
            }
        } else if (cleaned.contains(",")) {
            val parts = cleaned.split(",")
            cleaned = if (parts.last().length == 2) cleaned.replace(",", ".") else cleaned.replace(",", "")
        }
        val parsed = cleaned.toDoubleOrNull()?.let { round(it * 100.0) / 100.0 }
        return Pair(parsed, currency)
    }

    fun parseNodes(nodes: List<UiTextNode>): ParsedScreenSnapshot {
        val visibleTexts = nodes.map { it.text.trim() }.filter { it.isNotEmpty() }

        var mode = AccountMode.UNKNOWN
        if (visibleTexts.any { REAL_REGEX.containsMatchIn(it) }) {
            mode = AccountMode.REAL
        } else if (visibleTexts.any { DEMO_REGEX.containsMatchIn(it) }) {
            mode = AccountMode.DEMO
        }

        val marketClosed = visibleTexts.any { CLOSED_REGEX.containsMatchIn(it) }

        var countdownSeconds: Int? = null
        val visibleErrors = mutableListOf<String>()
        var livePrice: Double? = null
        var livePriceRaw: String? = null
        var livePriceY: Double? = null
        var activeAsset: String? = null
        var balanceText: String? = null
        var balanceValue: Double? = null
        var balanceCurrency = "UNKNOWN"
        val buttons = mutableMapOf<String, ButtonBox>()

        for (node in nodes) {
            val text = node.text.trim()
            if (text.isEmpty()) continue

            if (countdownSeconds == null) {
                COUNTDOWN_REGEX.find(text)?.let { m ->
                    val mins = m.groupValues[1].toIntOrNull()
                    val secs = m.groupValues[2].toIntOrNull()
                    if (mins != null && secs != null) {
                        countdownSeconds = mins * 60 + secs
                    }
                }
            }

            for ((errCode, errRegex) in ERROR_PATTERNS) {
                if (errRegex.containsMatchIn(text) && !visibleErrors.contains(errCode)) {
                    visibleErrors.add(errCode)
                }
            }

            if (activeAsset == null) {
                val sym = CompanionSafetyEngine.normalizeAsset(text)
                if (sym != null) {
                    activeAsset = sym
                    if (node.bounds != null && !buttons.containsKey("asset_selector")) {
                        buttons["asset_selector"] = node.bounds
                    }
                }
            }

            if (livePrice == null && !text.contains("$") && !text.contains("%") && !text.contains(":")) {
                LIVE_PRICE_REGEX.matchEntire(text)?.let { m ->
                    val rawVal = m.groupValues[1]
                    val numVal = rawVal.toDoubleOrNull()
                    if (numVal != null && numVal > 0.0) {
                        livePrice = round(numVal * 1_000_000.0) / 1_000_000.0
                        livePriceRaw = rawVal
                        livePriceY = node.bounds?.center()?.second
                    }
                }
            }

            if (balanceValue == null && CURRENCY_REGEX.containsMatchIn(text)) {
                val match = CURRENCY_REGEX.find(text)?.value
                val (valNum, cur) = parseBalance(match)
                if (valNum != null) {
                    balanceText = match
                    balanceValue = valNum
                    balanceCurrency = cur
                }
            }

            if (node.bounds != null) {
                if (!buttons.containsKey("buy") && BUY_REGEX.containsMatchIn(text)) {
                    buttons["buy"] = node.bounds
                } else if (!buttons.containsKey("sell") && SELL_REGEX.containsMatchIn(text)) {
                    buttons["sell"] = node.bounds
                } else if (!buttons.containsKey("stake_input") && STAKE_REGEX.containsMatchIn(text)) {
                    buttons["stake_input"] = node.bounds
                    buttons["stake"] = node.bounds
                } else if (!buttons.containsKey("timeframe_selector") && TIMEFRAME_REGEX.containsMatchIn(text)) {
                    buttons["timeframe_selector"] = node.bounds
                }
            }
        }

        return ParsedScreenSnapshot(
            accountMode = mode,
            activeAsset = activeAsset,
            balanceText = balanceText,
            balanceValue = balanceValue,
            balanceCurrency = balanceCurrency,
            marketClosed = marketClosed,
            countdownSeconds = countdownSeconds,
            visibleErrors = visibleErrors,
            livePrice = livePrice,
            livePriceRaw = livePriceRaw,
            livePriceY = livePriceY,
            detectedButtons = buttons,
            visibleTexts = visibleTexts.take(60)
        )
    }
}
