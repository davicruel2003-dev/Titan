package ai.titanvision.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ScreenTextParserTest {
    @Test
    fun extractsVisibleMarketLabelsWithoutCreatingASignal() {
        val parsed = ScreenTextParser.parse("EUR/USD OTC\n1m\n1.08452\nCOMPRA\nVENDA")
        assertEquals("EUR/USD", parsed.symbol)
        assertEquals("1m", parsed.timeframe)
        assertEquals("1.08452", parsed.decimalValue)
        assertTrue(parsed.showsBuy)
        assertTrue(parsed.showsSell)
    }

    @Test
    fun recognizesCryptoAndOtcSymbolsWithoutMatchingUiWords() {
        assertEquals("BTCUSDT.OTC", ScreenTextParser.parse("BTCUSDT.OTC 5m").symbol)
        assertEquals(null, ScreenTextParser.parse("Tela inicial aguardando").symbol)
    }

    @Test
    fun leavesMissingFieldsUnknown() {
        val parsed = ScreenTextParser.parse("Tela inicial\nAguardando dados")
        assertEquals(null, parsed.symbol)
        assertEquals(null, parsed.timeframe)
        assertEquals(null, parsed.decimalValue)
        assertFalse(parsed.showsBuy)
        assertFalse(parsed.showsSell)
    }
}
