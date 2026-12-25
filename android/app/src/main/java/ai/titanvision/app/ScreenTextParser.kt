package ai.titanvision.app

data class ScreenSnapshot(
    val symbol: String?,
    val timeframe: String?,
    val decimalValue: String?,
    val timer: String?,
    val showsBuy: Boolean,
    val showsSell: Boolean
)

object ScreenTextParser {
    private val symbolPattern = Regex("""\b[A-Z]{3}/[A-Z]{3}\b|\b(?:EUR|GBP|AUD|NZD|USD|CAD|CHF|JPY|XAU|XAG)[A-Z]{3}\b|\b[A-Z0-9]{3,12}(?:USDT|USD)(?:[-.]OTC)?\b|\b[A-Z0-9]{3,10}[-.]OTC\b""", RegexOption.IGNORE_CASE)
    private val timeframePattern = Regex("""\b\d{1,2}\s?(?:s|m|h|d|min|sec|hr)\b""", RegexOption.IGNORE_CASE)
    private val decimalPattern = Regex("""(?<![\w])\d{1,8}[.,]\d{1,10}(?![\w])""")
    private val timerPattern = Regex("""\b\d{1,2}:\d{2}\b""")
    private val nonSymbols = setOf("BUY", "SELL", "COMPRA", "VENDA", "CALL", "PUT", "OTC", "PRICE", "TIME")

    fun parse(text: String): ScreenSnapshot {
        val upper = text.uppercase()
        val symbol = symbolPattern.findAll(upper)
            .map { it.value }
            .firstOrNull { it !in nonSymbols && it.removeSuffix(".OTC").removeSuffix("-OTC") !in nonSymbols }
        return ScreenSnapshot(
            symbol = symbol,
            timeframe = timeframePattern.find(text)?.value,
            decimalValue = decimalPattern.find(text)?.value,
            timer = timerPattern.find(text)?.value,
            showsBuy = upper.contains("BUY") || upper.contains("COMPRA"),
            showsSell = upper.contains("SELL") || upper.contains("VENDA")
        )
    }
}
