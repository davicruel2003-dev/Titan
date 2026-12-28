package com.titan.companion.core

import kotlin.math.min
import kotlin.math.round

enum class VoiceIntent {
    OPERATE,
    STOP,
    UNKNOWN
}

data class ParsedVoiceCommand(
    val intent: VoiceIntent,
    val rawText: String,
    val stakeMode: String? = null,
    val requestedStake: Double? = null,
    val currency: String = "USD",
    val requestedAsset: String? = null,
    val targetAssetCount: Int? = null,
    val selectAllAssets: Boolean = false,
    val reason: String = ""
)

object VoiceCommandParser {
    private val STOP_REGEX = Regex("\\b(parar|pare|stop|cancelar|travar|kill\\s*switch|encerrar)\\b", RegexOption.IGNORE_CASE)
    private val OPERATE_REGEX = Regex("\\b(operar|iniciar|come[çc]ar|rodar|ativar)\\b", RegexOption.IGNORE_CASE)
    private val ALL_ASSETS_REGEX = Regex("\\b(todos\\s+os\\s+ativos|todos\\s+ativos|all\\s+assets)\\b", RegexOption.IGNORE_CASE)
    private val COUNT_ASSETS_REGEX = Regex("\\b(\\d+)\\s+ativos?\\b", RegexOption.IGNORE_CASE)
    private val NEGATIVE_REGEX = Regex("-\\s*\\d+(?:[.,]\\d+)?")
    private val CENTS_REGEX = Regex("(\\d+(?:[.,]\\d+)?)\\s*centavos?", RegexOption.IGNORE_CASE)
    private val AMOUNT_PREFIX_REGEX = Regex("(?:com|de|valor|entrada|stake|\\$|r\\$|us\\$)\\s*(?:r\\$|us\\$|\\$)?\\s*(\\d+(?:[.,]\\d+)?)", RegexOption.IGNORE_CASE)
    private val AMOUNT_SUFFIX_REGEX = Regex("(\\d+(?:[.,]\\d+)?)\\s*(?:d[óo]lar(?:es)?|usd|reais|real|brl)", RegexOption.IGNORE_CASE)
    private val BRL_REGEX = Regex("\\b(reais|real|brl)\\b|r\\$", RegexOption.IGNORE_CASE)

    fun parse(text: String?): ParsedVoiceCommand {
        val raw = text?.trim().orEmpty()
        if (raw.isEmpty()) {
            return ParsedVoiceCommand(VoiceIntent.UNKNOWN, "", reason = "EMPTY_COMMAND")
        }

        if (STOP_REGEX.containsMatchIn(raw)) {
            return ParsedVoiceCommand(
                intent = VoiceIntent.STOP,
                rawText = raw,
                reason = "VOICE_STOP_KILL_SWITCH"
            )
        }

        if (OPERATE_REGEX.containsMatchIn(raw)) {
            val asset = CompanionSafetyEngine.normalizeAsset(raw)
            val selectAll = ALL_ASSETS_REGEX.containsMatchIn(raw)
            val assetCount = if (!selectAll) {
                COUNT_ASSETS_REGEX.find(raw)?.groupValues?.getOrNull(1)?.toIntOrNull()?.let { n ->
                    if (n > 0) min(n, CompanionSafetyEngine.ASSET_CATALOG.size) else null
                }
            } else {
                null
            }
            val currency = if (BRL_REGEX.containsMatchIn(raw)) "BRL" else "USD"

            val negMatch = NEGATIVE_REGEX.find(raw)
            if (negMatch != null) {
                val negVal = negMatch.value.replace(" ", "").replace(",", ".").toDoubleOrNull()
                return ParsedVoiceCommand(
                    intent = VoiceIntent.OPERATE,
                    rawText = raw,
                    stakeMode = "EXPLICIT",
                    requestedStake = negVal,
                    currency = currency,
                    requestedAsset = asset,
                    targetAssetCount = assetCount,
                    selectAllAssets = selectAll,
                    reason = "INVALID_NEGATIVE_STAKE"
                )
            }

            var stake: Double? = null
            val centsMatch = CENTS_REGEX.find(raw)
            if (centsMatch != null) {
                val rawCents = centsMatch.groupValues[1].replace(",", ".").toDoubleOrNull()
                if (rawCents != null) {
                    stake = round((rawCents / 100.0) * 100.0) / 100.0
                }
            } else {
                val amtMatch = AMOUNT_PREFIX_REGEX.find(raw) ?: AMOUNT_SUFFIX_REGEX.find(raw)
                if (amtMatch != null) {
                    val rawAmt = amtMatch.groupValues[1].replace(",", ".").toDoubleOrNull()
                    if (rawAmt != null) {
                        stake = round(rawAmt * 100.0) / 100.0
                    }
                }
            }

            return ParsedVoiceCommand(
                intent = VoiceIntent.OPERATE,
                rawText = raw,
                stakeMode = if (stake != null) "EXPLICIT" else "AUTO",
                requestedStake = stake,
                currency = currency,
                requestedAsset = asset,
                targetAssetCount = assetCount,
                selectAllAssets = selectAll,
                reason = "VOICE_OPERATE_PARSED"
            )
        }

        return ParsedVoiceCommand(
            intent = VoiceIntent.UNKNOWN,
            rawText = raw,
            requestedAsset = CompanionSafetyEngine.normalizeAsset(raw),
            reason = "UNRECOGNIZED_VOICE_COMMAND"
        )
    }
}
