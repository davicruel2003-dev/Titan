package ai.titanvision.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class VoiceCommandParserTest {
    @Test
    fun detectsPortugueseWakeWordAndCommand() {
        assertEquals("abrir o aplicativo", VoiceCommandParser.commandAfterWakeWord("Járvis, abrir o aplicativo"))
    }

    @Test
    fun ignoresPhraseWithoutWakeWord() {
        assertNull(VoiceCommandParser.commandAfterWakeWord("abrir o aplicativo"))
    }

    @Test
    fun requiresACommandAfterWakeWord() {
        assertNull(VoiceCommandParser.commandAfterWakeWord("Jarvis"))
    }
}
