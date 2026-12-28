package com.titan.companion.core

import kotlin.math.max
import kotlin.math.min
import kotlin.math.round

enum class AccountMode {
    DEMO,
    REAL,
    UNKNOWN
}

data class ButtonBox(
    val x: Double,
    val y: Double,
    val w: Double,
    val h: Double
) {
    fun center(): Pair<Double, Double>? {
        if (x < 0.0 || y < 0.0 || w <= 0.0 || h <= 0.0) return null
        return Pair(round((x + w / 2.0) * 100.0) / 100.0, round((y + h / 2.0) * 100.0) / 100.0)
    }
}

data class StakeResult(
    val ok: Boolean,
    val stake: Double?,
    val mode: String,
    val reason: String,
    val martingale: String = CompanionSafetyEngine.MARTINGALE
)

data class TapGuardDecision(
    val allowed: Boolean,
    val reason: String
)

data class AssetCandidate(
    val symbol: String,
    val score: Double,
    val marketClosed: Boolean = false
)

object CompanionSafetyEngine {
    const val DECISION: String = "AGUARDAR"
    const val MARTINGALE: String = "1.0x_HARD_BLOCKED"
    const val MIN_STAKE_USD: Double = 1.00
    const val AUTO_STAKE_FRACTION: Double = 0.05

    val ASSET_CATALOG: List<String> = listOf(
        "BTCUSDT.OTC",
        "ETHUSDT.OTC",
        "SOLUSDT.OTC",
        "XRPUSDT.OTC",
        "ADAUSDT.OTC",
        "EURUSD.OTC",
        "GBPUSD.OTC",
        "EURGBP.OTC",
        "USDJPY.OTC",
        "GOOGLUSDT.OTC"
    )

    private val ASSET_ALIASES: Map<String, String> = mapOf(
        "BTC" to "BTCUSDT.OTC",
        "BITCOIN" to "BTCUSDT.OTC",
        "BTCUSDT" to "BTCUSDT.OTC",
        "BTCUSDT.OTC" to "BTCUSDT.OTC",
        "ETH" to "ETHUSDT.OTC",
        "ETHEREUM" to "ETHUSDT.OTC",
        "ETHUSDT" to "ETHUSDT.OTC",
        "ETHUSDT.OTC" to "ETHUSDT.OTC",
        "SOL" to "SOLUSDT.OTC",
        "SOLANA" to "SOLUSDT.OTC",
        "SOLUSDT" to "SOLUSDT.OTC",
        "SOLUSDT.OTC" to "SOLUSDT.OTC",
        "XRP" to "XRPUSDT.OTC",
        "XRPUSDT" to "XRPUSDT.OTC",
        "XRPUSDT.OTC" to "XRPUSDT.OTC",
        "ADA" to "ADAUSDT.OTC",
        "ADAUSDT" to "ADAUSDT.OTC",
        "ADAUSDT.OTC" to "ADAUSDT.OTC",
        "EURUSD" to "EURUSD.OTC",
        "EUR/USD" to "EURUSD.OTC",
        "EURUSD.OTC" to "EURUSD.OTC",
        "GBPUSD" to "GBPUSD.OTC",
        "GBP/USD" to "GBPUSD.OTC",
        "GBPUSD.OTC" to "GBPUSD.OTC",
        "EURGBP" to "EURGBP.OTC",
        "EUR/GBP" to "EURGBP.OTC",
        "EURGBP.OTC" to "EURGBP.OTC",
        "USDJPY" to "USDJPY.OTC",
        "USD/JPY" to "USDJPY.OTC",
        "USDJPY.OTC" to "USDJPY.OTC",
        "GOOGL" to "GOOGLUSDT.OTC",
        "GOOGLE" to "GOOGLUSDT.OTC",
        "GOOGLUSDT" to "GOOGLUSDT.OTC",
        "GOOGLUSDT.OTC" to "GOOGLUSDT.OTC"
    )

    fun normalizeAsset(raw: String?): String? {
        if (raw.isNullOrBlank()) return null
        val upper = raw.trim().uppercase()
        ASSET_ALIASES[upper]?.let { return it }
        val compact = upper.replace(Regex("\\s+"), "")
        ASSET_ALIASES[compact]?.let { return it }
        for (alias in ASSET_ALIASES.keys.sortedByDescending { it.length }) {
            val regex = Regex("(?<![A-Z0-9])${Regex.escape(alias)}(?![A-Z0-9])")
            if (regex.containsMatchIn(upper)) {
                return ASSET_ALIASES[alias]
            }
        }
        return normalizeDynamicAsset(upper)
    }

    private fun normalizeDynamicAsset(text: String): String? {
        val stripped = text.trim().uppercase()
        if (stripped.isEmpty()) return null
        if (stripped.contains(' ') && !stripped.contains('/')) return null
        val compact = stripped.replace(Regex("""\s+"""), "")
        val match = Regex("^([A-Z0-9]{2,16})(?:/([A-Z0-9]{2,12}))?(?:[.]OTC)?$").matchEntire(compact) ?: return null
        val base = match.groupValues[1] + match.groupValues[2]
        if (base.all { it.isDigit() } || base.length < 3) return null
        if (base.none { it.isLetter() }) return null
        return base + ".OTC"
    }

    fun canSwitchMode(target: AccountMode, confirmed: Boolean): Pair<Boolean, String> {
        if (target == AccountMode.UNKNOWN) return Pair(false, "INVALID_ACCOUNT_MODE")
        if (target == AccountMode.REAL && !confirmed) {
            return Pair(false, "REAL_MODE_CONFIRMATION_REQUIRED")
        }
        return Pair(true, "MODE_SET_${target.name}")
    }

    fun evaluateTapGuard(
        selectedMode: AccountMode,
        detectedScreenMode: AccountMode,
        armed: Boolean,
        killSwitch: Boolean,
        marketClosed: Boolean,
        visibleErrors: List<String> = emptyList()
    ): TapGuardDecision {
        if (killSwitch) {
            return TapGuardDecision(false, "BLOCKED_KILL_SWITCH")
        }
        if (selectedMode == AccountMode.UNKNOWN || detectedScreenMode == AccountMode.UNKNOWN || detectedScreenMode != selectedMode) {
            return TapGuardDecision(false, "BLOCKED_ACCOUNT_MODE_MISMATCH")
        }
        if (!armed) {
            return TapGuardDecision(false, "DISARMED")
        }
        if (marketClosed) {
            return TapGuardDecision(false, "BLOCKED_MARKET_CLOSED")
        }
        if (visibleErrors.isNotEmpty()) {
            return TapGuardDecision(false, "BLOCKED_VISIBLE_UI_ERROR")
        }
        return TapGuardDecision(true, "TAP_AUTHORIZED_${selectedMode.name}")
    }

    fun calculateStake(
        bankroll: Double?,
        explicitStake: Double? = null,
        minStake: Double = MIN_STAKE_USD,
        strictCap: Double? = null
    ): StakeResult {
        if (bankroll == null || bankroll <= 0.0) {
            return StakeResult(false, null, if (explicitStake != null) "EXPLICIT" else "AUTO", "INSUFFICIENT_OR_UNKNOWN_BANKROLL")
        }
        val cap = if (strictCap != null) min(bankroll, strictCap) else bankroll
        if (cap < minStake) {
            return StakeResult(false, null, if (explicitStake != null) "EXPLICIT" else "AUTO", "BANKROLL_BELOW_MIN_STAKE")
        }
        if (explicitStake != null) {
            if (explicitStake <= 0.0) {
                return StakeResult(false, null, "EXPLICIT", "INVALID_NON_POSITIVE_STAKE")
            }
            val rounded = round(explicitStake * 100.0) / 100.0
            if (rounded < minStake) {
                return StakeResult(true, minStake, "EXPLICIT_CLAMPED_MIN", "CLAMPED_TO_MIN_STAKE")
            }
            if (rounded > cap) {
                val capped = round(cap * 100.0) / 100.0
                return StakeResult(true, capped, "EXPLICIT_CLAMPED_CAP", "CLAMPED_TO_BANKROLL_CAP")
            }
            return StakeResult(true, rounded, "EXPLICIT", "EXPLICIT_STAKE_ACCEPTED")
        }
        val autoVal = round(min(max(minStake, bankroll * AUTO_STAKE_FRACTION), cap) * 100.0) / 100.0
        return StakeResult(true, autoVal, "AUTO", "AUTO_CONSERVATIVE_BANKROLL_STAKE")
    }

    fun selectOpenAssets(
        candidates: List<AssetCandidate>,
        preferredAsset: String? = null,
        targetAssetCount: Int? = null,
        selectAll: Boolean = false
    ): List<String> {
        val openPool = candidates
            .mapNotNull { c ->
                val sym = normalizeAsset(c.symbol) ?: return@mapNotNull null
                if (c.marketClosed) null else AssetCandidate(sym, c.score, false)
            }
            .sortedByDescending { it.score }

        if (openPool.isEmpty()) return emptyList()

        val normPref = normalizeAsset(preferredAsset)
        if (normPref != null && !selectAll && targetAssetCount == null) {
            if (openPool.any { it.symbol == normPref }) {
                return listOf(normPref)
            }
        }
        if (selectAll) {
            return openPool.map { it.symbol }
        }
        if (targetAssetCount != null && targetAssetCount > 0) {
            return openPool.take(targetAssetCount).map { it.symbol }
        }
        return listOf(openPool.first().symbol)
    }
}
