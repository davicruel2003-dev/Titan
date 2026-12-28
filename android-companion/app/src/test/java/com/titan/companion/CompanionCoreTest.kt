package com.titan.companion

import com.titan.companion.core.AccountMode
import com.titan.companion.core.AssetCandidate
import com.titan.companion.core.ButtonBox
import com.titan.companion.core.CompanionSafetyEngine
import com.titan.companion.core.ScreenTreeParser
import com.titan.companion.core.UiTextNode
import com.titan.companion.core.VoiceCommandParser
import com.titan.companion.core.VoiceIntent
import com.titan.companion.core.OrbState
import com.titan.companion.core.UltronWakeWord
import com.titan.companion.core.WakeRoute
import com.titan.companion.core.OrbHysteresis
import com.titan.companion.core.OrbOverlayMath
import com.titan.companion.core.OrbSingletonState
import com.titan.companion.core.UltronVoiceProfile
import com.titan.companion.core.OrbAudioLevel
import com.titan.companion.core.JarvisVoiceSelector
import com.titan.companion.core.VoiceCandidate
import com.titan.companion.core.JarvisLocalResponder
import com.titan.companion.core.JarvisConversationGate
import com.titan.companion.core.BargeInDetector
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CompanionCoreTest {

    @Test
    fun testDefaultModeIsDemoAndRealRequiresExplicitConfirmation() {
        assertEquals(AccountMode.DEMO, CompanionStateHolder.selectedMode)
        val (blockedReal, reasonNo) = CompanionSafetyEngine.canSwitchMode(AccountMode.REAL, confirmed = false)
        assertFalse(blockedReal)
        assertEquals("REAL_MODE_CONFIRMATION_REQUIRED", reasonNo)

        val (allowedReal, reasonYes) = CompanionSafetyEngine.canSwitchMode(AccountMode.REAL, confirmed = true)
        assertTrue(allowedReal)
        assertEquals("MODE_SET_REAL", reasonYes)
    }

    @Test
    fun testModeMatchGuardBlocksMismatchAndAllowsMatchingScreen() {
        val mismatchDemoOnReal = CompanionSafetyEngine.evaluateTapGuard(
            selectedMode = AccountMode.DEMO,
            detectedScreenMode = AccountMode.REAL,
            armed = true,
            killSwitch = false,
            marketClosed = false
        )
        assertFalse(mismatchDemoOnReal.allowed)
        assertEquals("BLOCKED_ACCOUNT_MODE_MISMATCH", mismatchDemoOnReal.reason)

        val mismatchUnknown = CompanionSafetyEngine.evaluateTapGuard(
            selectedMode = AccountMode.DEMO,
            detectedScreenMode = AccountMode.UNKNOWN,
            armed = true,
            killSwitch = false,
            marketClosed = false
        )
        assertFalse(mismatchUnknown.allowed)
        assertEquals("BLOCKED_ACCOUNT_MODE_MISMATCH", mismatchUnknown.reason)

        val matchDemo = CompanionSafetyEngine.evaluateTapGuard(
            selectedMode = AccountMode.DEMO,
            detectedScreenMode = AccountMode.DEMO,
            armed = true,
            killSwitch = false,
            marketClosed = false
        )
        assertTrue(matchDemo.allowed)

        val matchReal = CompanionSafetyEngine.evaluateTapGuard(
            selectedMode = AccountMode.REAL,
            detectedScreenMode = AccountMode.REAL,
            armed = true,
            killSwitch = false,
            marketClosed = false
        )
        assertTrue(matchReal.allowed)
    }

    @Test
    fun testKillSwitchHaltsInBothModesAndClosedMarketBlocked() {
        for (mode in listOf(AccountMode.DEMO, AccountMode.REAL)) {
            val res = CompanionSafetyEngine.evaluateTapGuard(
                selectedMode = mode,
                detectedScreenMode = mode,
                armed = true,
                killSwitch = true,
                marketClosed = false
            )
            assertFalse(res.allowed)
            assertEquals("BLOCKED_KILL_SWITCH", res.reason)
        }

        val closed = CompanionSafetyEngine.evaluateTapGuard(
            selectedMode = AccountMode.DEMO,
            detectedScreenMode = AccountMode.DEMO,
            armed = true,
            killSwitch = false,
            marketClosed = true
        )
        assertFalse(closed.allowed)
        assertEquals("BLOCKED_MARKET_CLOSED", closed.reason)
    }

    @Test
    fun testScreenTreeParsingBankrollButtonsAndClosedMarket() {
        val snap = ScreenTreeParser.parseNodes(
            listOf(
                UiTextNode("Conta Demo"),
                UiTextNode("US$ 20.00"),
                UiTextNode("BTCUSDT.OTC", ButtonBox(20.0, 40.0, 200.0, 60.0)),
                UiTextNode("COMPRAR", ButtonBox(100.0, 600.0, 180.0, 80.0)),
                UiTextNode("VENDER", ButtonBox(320.0, 600.0, 180.0, 80.0)),
                UiTextNode("Valor", ButtonBox(100.0, 500.0, 140.0, 60.0))
            )
        )
        assertEquals(AccountMode.DEMO, snap.accountMode)
        assertEquals("BTCUSDT.OTC", snap.activeAsset)
        assertEquals(20.0, snap.balanceValue ?: 0.0, 0.001)
        assertEquals("USD", snap.balanceCurrency)
        assertFalse(snap.marketClosed)
        assertEquals(Pair(190.0, 640.0), snap.detectedButtons["buy"]?.center())
        assertTrue(snap.detectedButtons.containsKey("sell"))
        assertTrue(snap.detectedButtons.containsKey("stake"))

        val closedSnap = ScreenTreeParser.parseNodes(
            listOf(UiTextNode("Conta Demo"), UiTextNode("R$ 40,00"), UiTextNode("Mercado fechado"))
        )
        assertTrue(closedSnap.marketClosed)
        assertEquals(40.0, closedSnap.balanceValue ?: 0.0, 0.001)
        assertEquals("BRL", closedSnap.balanceCurrency)
    }

    @Test
    fun testStakeCalculationAutoAndExplicitWithMartingaleBlocked() {
        val auto20 = CompanionSafetyEngine.calculateStake(20.0)
        assertTrue(auto20.ok)
        assertEquals(1.0, auto20.stake ?: 0.0, 0.001)
        assertEquals("1.0x_HARD_BLOCKED", auto20.martingale)

        val explicitCap = CompanionSafetyEngine.calculateStake(20.0, explicitStake = 50.0)
        assertTrue(explicitCap.ok)
        assertEquals(20.0, explicitCap.stake ?: 0.0, 0.001)

        val explicitMin = CompanionSafetyEngine.calculateStake(20.0, explicitStake = 0.50)
        assertTrue(explicitMin.ok)
        assertEquals(1.0, explicitMin.stake ?: 0.0, 0.001)

        val negative = CompanionSafetyEngine.calculateStake(20.0, explicitStake = -5.0)
        assertFalse(negative.ok)
    }

    @Test
    fun testVoiceCommandParsingSingleAndMultiAssetCounts() {
        val vAuto = VoiceCommandParser.parse("Ultron, operar")
        assertEquals(VoiceIntent.OPERATE, vAuto.intent)
        assertEquals("AUTO", vAuto.stakeMode)
        assertNull(vAuto.targetAssetCount)

        val v20 = VoiceCommandParser.parse("Ultron, operar com 20 dólares")
        assertEquals(VoiceIntent.OPERATE, v20.intent)
        assertEquals(20.0, v20.requestedStake ?: 0.0, 0.001)

        val v50c = VoiceCommandParser.parse("Ultron, operar com 50 centavos")
        assertEquals(0.50, v50c.requestedStake ?: 0.0, 0.001)

        val vEth = VoiceCommandParser.parse("Ultron, operar em ETH com 5 dólares")
        assertEquals("ETHUSDT.OTC", vEth.requestedAsset)
        assertEquals(5.0, vEth.requestedStake ?: 0.0, 0.001)

        val v4 = VoiceCommandParser.parse("Ultron, operar em 4 ativos")
        assertEquals(4, v4.targetAssetCount)
        assertFalse(v4.selectAllAssets)

        val v10 = VoiceCommandParser.parse("Ultron, operar em 10 ativos")
        assertEquals(10, v10.targetAssetCount)

        val vAll = VoiceCommandParser.parse("Ultron, operar em todos os ativos")
        assertTrue(vAll.selectAllAssets)

        val vStop = VoiceCommandParser.parse("Ultron, parar")
        assertEquals(VoiceIntent.STOP, vStop.intent)
    }

    @Test
    fun testMultiAssetSelectionExcludesClosedMarkets() {
        val candidates = CompanionSafetyEngine.ASSET_CATALOG.mapIndexed { idx, sym ->
            AssetCandidate(sym, score = 0.95 - idx * 0.02, marketClosed = (idx == 0))
        }
        val top4 = CompanionSafetyEngine.selectOpenAssets(candidates, targetAssetCount = 4)
        assertEquals(4, top4.size)
        assertFalse(top4.contains("BTCUSDT.OTC"))

        val allOpen = CompanionSafetyEngine.selectOpenAssets(candidates, selectAll = true)
        assertEquals(9, allOpen.size)
    }

    @Test
    fun testCountdownVisibleErrorsBlockTapAndDynamicButtonCoordinates() {
        val snap1 = ScreenTreeParser.parseNodes(
            listOf(
                UiTextNode("Conta Demo"),
                UiTextNode("$20.00"),
                UiTextNode("0:15"),
                UiTextNode("M1", ButtonBox(300.0, 400.0, 90.0, 40.0)),
                UiTextNode("COMPRAR", ButtonBox(100.0, 500.0, 200.0, 80.0)),
                UiTextNode("Valor", ButtonBox(50.0, 400.0, 120.0, 50.0)),
                UiTextNode("Saldo insuficiente")
            )
        )
        assertEquals(15, snap1.countdownSeconds)
        assertTrue(snap1.visibleErrors.contains("SALDO_INSUFICIENTE"))
        assertTrue(snap1.detectedButtons.containsKey("stake_input"))
        assertTrue(snap1.detectedButtons.containsKey("timeframe_selector"))
        assertEquals(Pair(200.0, 540.0), snap1.detectedButtons["buy"]?.center())

        val guardErr = CompanionSafetyEngine.evaluateTapGuard(
            selectedMode = AccountMode.DEMO,
            detectedScreenMode = AccountMode.DEMO,
            armed = true,
            killSwitch = false,
            marketClosed = false,
            visibleErrors = snap1.visibleErrors
        )
        assertFalse(guardErr.allowed)
        assertEquals("BLOCKED_VISIBLE_UI_ERROR", guardErr.reason)

        // Shifted layout updates coordinates dynamically
        val snap2 = ScreenTreeParser.parseNodes(
            listOf(
                UiTextNode("Conta Demo"),
                UiTextNode("$20.00"),
                UiTextNode("00:42"),
                UiTextNode("COMPRAR", ButtonBox(160.0, 620.0, 200.0, 80.0))
            )
        )
        assertEquals(42, snap2.countdownSeconds)
        assertTrue(snap2.visibleErrors.isEmpty())
        assertEquals(Pair(260.0, 660.0), snap2.detectedButtons["buy"]?.center())
    }

    @Test
    fun testLivePriceExtractionAndTickDeltaTracking() {
        val snap1 = ScreenTreeParser.parseNodes(
            listOf(
                UiTextNode("Conta Demo"),
                UiTextNode("$20.00"),
                UiTextNode("1.08452", ButtonBox(900.0, 300.0, 120.0, 30.0))
            )
        )
        assertEquals(1.08452, snap1.livePrice ?: 0.0, 0.000001)
        assertEquals("1.08452", snap1.livePriceRaw)
        assertEquals(315.0, snap1.livePriceY ?: 0.0, 0.01)

        val deltaUp = ScreenTreeParser.computeTickDelta(1.08452, 1.08462)
        assertEquals(0.00010, deltaUp ?: 0.0, 0.0000001)

        val deltaDown = ScreenTreeParser.computeTickDelta(1.08462, 1.08457)
        assertEquals(-0.00005, deltaDown ?: 0.0, 0.0000001)
    }

    @Test
    fun testOrbStateVisualParametersOrderingAndStoppedIsStatic() {
        val idle = OrbState.IDLE.visual()
        val monitoring = OrbState.MONITORING.visual()
        val speaking = OrbState.SPEAKING.visual()
        val stopped = OrbState.STOPPED.visual()

        assertEquals("EM ESPERA", OrbState.IDLE.label)
        assertEquals("MONITORANDO", OrbState.MONITORING.label)
        assertEquals("FALANDO", OrbState.SPEAKING.label)
        assertEquals("PARADO", OrbState.STOPPED.label)

        assertEquals(0.78f, idle.scale, 0.0001f)
        assertEquals(0.92f, monitoring.scale, 0.0001f)
        assertEquals(1.05f, speaking.scale, 0.0001f)

        assertTrue(speaking.scale > monitoring.scale)
        assertTrue(monitoring.scale > idle.scale)
        assertTrue(speaking.rotationSpeed > monitoring.rotationSpeed)
        assertTrue(monitoring.rotationSpeed > idle.rotationSpeed)
        assertTrue(speaking.waveSpeed > monitoring.waveSpeed)
        assertTrue(monitoring.waveSpeed > idle.waveSpeed)
        assertTrue(speaking.waveAmplitude > monitoring.waveAmplitude)
        assertTrue(monitoring.waveAmplitude > idle.waveAmplitude)

        assertFalse(stopped.animated)
        assertTrue(stopped.muted)
        assertEquals(0f, stopped.rotationSpeed, 0.0001f)
        assertEquals(0f, stopped.waveSpeed, 0.0001f)
        assertEquals(0f, stopped.waveAmplitude, 0.0001f)
        assertTrue(monitoring.coreVisible)
        assertFalse(idle.coreVisible)

        assertEquals(OrbState.STOPPED, OrbState.resolve(killSwitch = true, speaking = true, monitoring = true))
        assertEquals(OrbState.SPEAKING, OrbState.resolve(killSwitch = false, speaking = true, monitoring = true))
        assertEquals(OrbState.MONITORING, OrbState.resolve(killSwitch = false, speaking = false, monitoring = true))
        assertEquals(OrbState.IDLE, OrbState.resolve(killSwitch = false, speaking = false, monitoring = false))

        assertEquals(0.86f, UltronVoiceProfile.PITCH, 0.0001f)
        assertEquals(0.94f, UltronVoiceProfile.SPEECH_RATE, 0.0001f)
    }

    @Test
    fun testDynamicMultiAssetSelectionKeepsSymbolsOutsideSeedCatalog() {
        val dynamic = listOf(
            "BTCUSDT.OTC", "ETHUSDT.OTC", "SOLUSDT.OTC", "XRPUSDT.OTC", "ADAUSDT.OTC",
            "EURUSD.OTC", "GBPUSD.OTC", "EURGBP.OTC", "USDJPY.OTC", "GOOGLUSDT.OTC",
            "NZDUSD.OTC", "AUDCAD.OTC", "DOGEUSDT.OTC", "USDCHF.OTC", "NZDJPY.OTC", "LTCUSDT.OTC"
        )
        assertEquals("NZDUSD.OTC", CompanionSafetyEngine.normalizeAsset("NZDUSD.OTC"))
        assertEquals("AUDCAD.OTC", CompanionSafetyEngine.normalizeAsset("AUDCAD"))
        assertEquals("DOGEUSDT.OTC", CompanionSafetyEngine.normalizeAsset("DOGEUSDT.OTC"))
        assertEquals("NZDUSD.OTC", CompanionSafetyEngine.normalizeAsset("NZD/USD"))

        val candidates = dynamic.mapIndexed { idx, sym ->
            AssetCandidate(sym, score = 0.99 - idx * 0.01, marketClosed = false)
        }
        val allOpen = CompanionSafetyEngine.selectOpenAssets(candidates, selectAll = true)
        assertEquals(16, allOpen.size)
        assertTrue(allOpen.contains("NZDUSD.OTC"))
        assertTrue(allOpen.contains("AUDCAD.OTC"))
        assertTrue(allOpen.contains("DOGEUSDT.OTC"))

        val top15 = CompanionSafetyEngine.selectOpenAssets(candidates, targetAssetCount = 15)
        assertEquals(15, top15.size)

        val voice15 = VoiceCommandParser.parse("Ultron, operar em 15 ativos")
        assertEquals(15, voice15.targetAssetCount)
    }

    @Test
    fun testOrbPositionClampingKeepsOrbInsideScreenBounds() {
        val topLeft = OrbOverlayMath.clampPosition(-40, -10, 100, 120, 1080, 1920)
        assertEquals(0, topLeft.first)
        assertEquals(0, topLeft.second)

        val bottomRight = OrbOverlayMath.clampPosition(2000, 3000, 100, 120, 1080, 1920)
        assertEquals(980, bottomRight.first)
        assertEquals(1800, bottomRight.second)

        val inside = OrbOverlayMath.clampPosition(240, 360, 100, 120, 1080, 1920)
        assertEquals(240, inside.first)
        assertEquals(360, inside.second)
    }

    @Test
    fun testDismissHitZoneMathAtBottomCenter() {
        val zone = OrbOverlayMath.dismissZoneCenter(1080, 1920, 64, 28)
        assertEquals(540f, zone.first, 0.01f)
        assertEquals(1920f - 28f - 32f, zone.second, 0.01f)

        assertTrue(
            OrbOverlayMath.isInsideDismissZone(zone.first, zone.second, zone.first, zone.second, 40f)
        )
        assertTrue(
            OrbOverlayMath.isInsideDismissZone(zone.first + 30f, zone.second, zone.first, zone.second, 40f)
        )
        assertFalse(
            OrbOverlayMath.isInsideDismissZone(zone.first + 80f, zone.second, zone.first, zone.second, 40f)
        )
        assertFalse(
            OrbOverlayMath.isInsideDismissZone(20f, 20f, zone.first, zone.second, 40f)
        )
    }

    @Test
    fun testOrbSingletonAttachIsIdempotent() {
        OrbSingletonState.resetForTest()
        assertTrue(OrbSingletonState.requestOrbAttach())
        assertFalse(OrbSingletonState.requestOrbAttach())
        assertEquals(1, OrbSingletonState.orbAttachCount)
        assertTrue(OrbSingletonState.orbAttached)

        assertTrue(OrbSingletonState.requestDismissAttach())
        assertFalse(OrbSingletonState.requestDismissAttach())
        assertEquals(1, OrbSingletonState.dismissAttachCount)

        OrbSingletonState.releaseOrb()
        assertFalse(OrbSingletonState.orbAttached)
        assertTrue(OrbSingletonState.requestOrbAttach())
        assertEquals(2, OrbSingletonState.orbAttachCount)

        OrbSingletonState.releaseDismiss()
        assertFalse(OrbSingletonState.dismissAttached)
        OrbSingletonState.resetForTest()
    }

    @Test
    fun testWakeWordDetectionAndRouting() {
        assertTrue(UltronWakeWord.containsWakeWord("Ultron"))
        assertTrue(UltronWakeWord.containsWakeWord("ultro"))
        assertTrue(UltronWakeWord.containsWakeWord("ei ultron"))
        assertTrue(UltronWakeWord.isWakeOnly("Ultron"))
        assertTrue(UltronWakeWord.isWakeOnly("Ei Ultron"))
        assertTrue(UltronWakeWord.isWakeOnly("Olá Ultron"))
        assertTrue(UltronWakeWord.isWakeOnly("O Ultron"))

        assertEquals(WakeRoute.WAKE_ONLY, UltronWakeWord.route("Ultron", false).route)
        assertEquals(WakeRoute.WAKE_ONLY, UltronWakeWord.route("ultro", false).route)
        assertEquals(WakeRoute.WAKE_ONLY, UltronWakeWord.route("ei ultron", false).route)

        val operate = UltronWakeWord.route("Ultron operar com 20 dólares", false)
        assertEquals(WakeRoute.CONTROL_COMMAND, operate.route)

        val bank = UltronWakeWord.route("Ultron qual a banca", false)
        assertEquals(WakeRoute.CHAT, bank.route)

        assertEquals(WakeRoute.IGNORE, UltronWakeWord.route("qual a banca", false).route)
        assertEquals(WakeRoute.CHAT, UltronWakeWord.route("qual a banca", true).route)
        assertEquals(WakeRoute.CONTROL_COMMAND, UltronWakeWord.route("operar com 20 dólares", true).route)
    }

    @Test
    fun testOrbHysteresisHoldsMonitoringAndListeningHasPriority() {
        val now = 100_000L
        assertTrue(
            OrbHysteresis.monitoringActive(
                accessibilityConnected = false,
                paused = false,
                lastMonitoringAtMs = now - 5_000L,
                nowMs = now
            )
        )
        assertFalse(
            OrbHysteresis.monitoringActive(
                accessibilityConnected = false,
                paused = false,
                lastMonitoringAtMs = now - 16_000L,
                nowMs = now
            )
        )
        assertFalse(
            OrbHysteresis.monitoringActive(
                accessibilityConnected = true,
                paused = true,
                lastMonitoringAtMs = now,
                nowMs = now
            )
        )
        assertEquals(
            OrbState.LISTENING,
            OrbState.resolve(killSwitch = false, speaking = false, monitoring = true, listening = true)
        )
        assertEquals(
            OrbState.SPEAKING,
            OrbState.resolve(killSwitch = false, speaking = true, monitoring = true, listening = true)
        )
        assertEquals("OUVINDO", OrbState.LISTENING.label)
    }

    @Test
    fun testJarvisWakeWordIsPrimaryAndUltronRemainsAlias() {
        assertTrue(UltronWakeWord.containsWakeWord("Jarvis"))
        assertTrue(UltronWakeWord.containsWakeWord("járvis"))
        assertTrue(UltronWakeWord.containsWakeWord("javis"))
        assertTrue(UltronWakeWord.containsWakeWord("javes"))
        assertTrue(UltronWakeWord.containsWakeWord("jarves"))
        assertTrue(UltronWakeWord.containsWakeWord("ei jarvis"))
        assertTrue(UltronWakeWord.isWakeOnly("Jarvis"))
        assertTrue(UltronWakeWord.isWakeOnly("Ei Jarvis"))
        assertTrue(UltronWakeWord.isWakeOnly("Olá Jarvis"))
        assertTrue(UltronWakeWord.isWakeOnly("Oi Jarvis"))
        assertEquals(WakeRoute.WAKE_ONLY, UltronWakeWord.route("Jarvis", false).route)
        assertEquals(WakeRoute.WAKE_ONLY, UltronWakeWord.route("ei jarvis", false).route)
        assertEquals(WakeRoute.WAKE_ONLY, UltronWakeWord.route("javis", false).route)
        assertEquals(WakeRoute.CONTROL_COMMAND, UltronWakeWord.route("Jarvis operar com 20 dólares", false).route)
        assertEquals(WakeRoute.CHAT, UltronWakeWord.route("Jarvis qual a banca", false).route)
        assertEquals(WakeRoute.WAKE_ONLY, UltronWakeWord.route("Ultron", false).route)
    }

    @Test
    fun testAudioLevelKeepsOuterRibbonCalmWhenSilentAndScalesWithVolume() {
        assertEquals(0f, OrbAudioLevel.normalizeMicRms(-2f), 0.0001f)
        assertEquals(0f, OrbAudioLevel.normalizeMicRms(1.5f), 0.0001f)
        val quiet = OrbAudioLevel.normalizeMicRms(4f)
        val loud = OrbAudioLevel.normalizeMicRms(9f)
        assertTrue(quiet > 0f)
        assertTrue(loud > quiet)
        assertEquals(1f, OrbAudioLevel.normalizeMicRms(12f), 0.0001f)

        assertEquals(0f, OrbAudioLevel.ribbonAmplitude(100f, 0f), 0.0001f)
        assertTrue(OrbAudioLevel.ribbonAmplitude(100f, 0.8f) > OrbAudioLevel.ribbonAmplitude(100f, 0.2f))

        val rising = OrbAudioLevel.smooth(0f, 1f)
        assertTrue(rising in 0.25f..0.35f)
        val falling = OrbAudioLevel.smooth(1f, 0f)
        assertTrue(falling in 0.65f..0.75f)
        var level = 1f
        repeat(12) { level = OrbAudioLevel.smooth(level, 0f) }
        assertEquals(0f, level, 0.0001f)

        assertEquals(0.6f, OrbAudioLevel.effectiveLevel(0.6f, 1000L, 1100L), 0.0001f)
        assertEquals(0f, OrbAudioLevel.effectiveLevel(0.6f, 1000L, 1300L), 0.0001f)

        val silence = ByteArray(64)
        assertEquals(0f, OrbAudioLevel.pcmRmsLevel(silence), 0.0001f)
        val loudPcm = ByteArray(64)
        var i = 0
        while (i + 1 < loudPcm.size) {
            loudPcm[i] = 0x00
            loudPcm[i + 1] = 0x40
            i += 2
        }
        assertTrue(OrbAudioLevel.pcmRmsLevel(loudPcm) > 0.4f)
    }

    @Test
    fun testJarvisVoiceSelectorPrefersMalePtBrAndFlagsFemaleOnlyDevices() {
        fun v(name: String, network: Boolean = false) = VoiceCandidate(name, "pt", "BR", network)
        val mixed = listOf(
            v("pt-br-x-afs-local"),
            v("pt-br-x-ptb-local"),
            v("pt-br-x-pte-network", true),
            v("pt-br-x-ptd-local"),
            v("pt-br-x-pte-local")
        )
        val picked = JarvisVoiceSelector.pickBestMalePtBrVoice(mixed)
        assertEquals("pt-br-x-ptd-local", picked.name)
        assertTrue(picked.maleVoiceInstalled)
        assertEquals(0.86f, picked.pitch, 0.0001f)
        assertEquals(0.94f, picked.speechRate, 0.0001f)

        val pteOnly = JarvisVoiceSelector.pickBestMalePtBrVoice(listOf(v("pt-br-x-afs-local"), v("pt-br-x-pte-local")))
        assertEquals("pt-br-x-pte-local", pteOnly.name)

        val femaleOnly = JarvisVoiceSelector.pickBestMalePtBrVoice(listOf(v("pt-br-x-afs-local"), v("pt-br-x-ptb-local")))
        assertFalse(femaleOnly.maleVoiceInstalled)
        assertEquals(0.90f, femaleOnly.pitch, 0.0001f)
        assertEquals(0.96f, femaleOnly.speechRate, 0.0001f)

        val manual = JarvisVoiceSelector.pickBestMalePtBrVoice(mixed, "pt-br-x-pte-local")
        assertEquals("pt-br-x-pte-local", manual.name)
        assertEquals("pt-br-x-afs-local", JarvisVoiceSelector.nextVoiceName(listOf(v("pt-br-x-afs-local"), v("pt-br-x-ptd-local")), "pt-br-x-ptd-local"))
    }

    @Test
    fun testJarvisLocalResponderAnswersGreetingsOfflineAndLeavesMarketQuestionsForChat() {
        JarvisLocalResponder.resetRotation()
        assertEquals("Sim, senhor. Estou escutando.", JarvisLocalResponder.replyFor("Jarvis, você tá me escutando?", null))
        assertEquals("Bom dia, senhor. Estou à disposição.", JarvisLocalResponder.replyFor("bom dia", null))
        assertEquals("Eu sou o Jarvis, assistente do TITAN, senhor.", JarvisLocalResponder.replyFor("quem é você?", null))
        assertEquals("Sim, senhor. Estou ouvindo.", JarvisLocalResponder.replyFor("não entendi", "Sim, senhor. Estou ouvindo."))
        assertEquals(JarvisLocalResponder.WAKE_REPLY, JarvisLocalResponder.replyFor("Jarvis", null))
        assertNull(JarvisLocalResponder.replyFor("Jarvis qual a banca", null))
        assertEquals(WakeRoute.CHAT, UltronWakeWord.route("Jarvis qual a banca", false).route)
        assertEquals(WakeRoute.WAKE_ONLY, UltronWakeWord.route("Jarvis", false).route)
    }

    @Test
    fun testPassiveStandbyIgnoresSpeechWithoutJarvisWakeWord() {
        assertFalse(JarvisConversationGate.acceptsUtterance("bom dia", false))
        assertFalse(JarvisConversationGate.acceptsUtterance("você tá me escutando?", false))
        assertFalse(JarvisConversationGate.acceptsUtterance("qual a banca", false))
        assertFalse(JarvisConversationGate.acceptsUtterance("", false))
        assertTrue(JarvisConversationGate.acceptsUtterance("Jarvis", false))
        assertTrue(JarvisConversationGate.acceptsUtterance("ei jarvis", false))
        assertTrue(JarvisConversationGate.acceptsUtterance("qual a banca", true))
        assertFalse(JarvisConversationGate.drivesMicLevel(false, false))
        assertTrue(JarvisConversationGate.drivesMicLevel(true, false))
        assertTrue(JarvisConversationGate.drivesMicLevel(false, true))
        assertEquals(WakeRoute.IGNORE, UltronWakeWord.route("bom dia", false).route)
    }

    // ---- PROPOSTA GB-157 (não compilada): testes novos para os patches ----

    @Test
    fun testWakeReplyGreetsJeffAndLocalRepliesVary() {
        JarvisLocalResponder.resetRotation()
        assertEquals("Olá, Jeff. O que vamos fazer?", JarvisLocalResponder.WAKE_REPLY)
        assertEquals("Olá, Jeff. O que vamos fazer?", JarvisLocalResponder.replyFor("Jarvis", null))
        val a = JarvisLocalResponder.replyFor("quem é você?", null)
        val b = JarvisLocalResponder.replyFor("quem é você?", null)
        assertTrue(a != null && a.contains("Jarvis"))
        assertTrue(a != b)
        assertNull(JarvisLocalResponder.replyFor("Jarvis qual a banca", null))
    }

    @Test
    fun testEndConversationPhrasesDoNotCatchMarketQuestions() {
        assertTrue(JarvisLocalResponder.isEndConversation("tchau"))
        assertTrue(JarvisLocalResponder.isEndConversation("Jarvis, encerrar conversa"))
        assertFalse(JarvisLocalResponder.isEndConversation("qual a banca"))
        assertFalse(JarvisLocalResponder.isEndConversation("parar"))
    }

    private fun pcmFrame(amplitude: Int): ByteArray {
        val out = ByteArray(640)
        var i = 0
        while (i + 1 < out.size) {
            val v = if ((i / 2) % 2 == 0) amplitude else -amplitude
            out[i] = (v and 0xFF).toByte()
            out[i + 1] = ((v shr 8) and 0xFF).toByte()
            i += 2
        }
        return out
    }

    @Test
    fun testBargeInDetectorIgnoresEchoAndFiresOnSustainedUserSpeech() {
        val detector = BargeInDetector()
        val echo = pcmFrame(600)      // eco baixo do alto-falante
        val user = pcmFrame(9000)     // voz do usuário perto do microfone
        repeat(40) { assertFalse(detector.onFrame(echo)) }
        var fired = false
        repeat(8) { if (detector.onFrame(user)) fired = true }
        assertTrue(fired)
        // Depois de disparar, não dispara de novo até reset().
        assertFalse(detector.onFrame(user))
        detector.reset()
        assertFalse(detector.triggered)
    }

    @Test
    fun testBargeInDetectorDoesNotFireOnShortNoiseBurst() {
        val detector = BargeInDetector()
        repeat(20) { detector.onFrame(pcmFrame(500)) }
        assertFalse(detector.onFrame(pcmFrame(9000)))
        assertFalse(detector.onFrame(pcmFrame(9000)))
        repeat(10) { assertFalse(detector.onFrame(pcmFrame(500))) }
    }
}
