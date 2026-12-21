package ai.titanvision.app

import java.text.Normalizer
import java.util.Locale

object VoiceCommandParser {
    fun commandAfterWakeWord(transcript: String): String? {
        val normalized = Normalizer.normalize(transcript, Normalizer.Form.NFD)
            .replace("\\p{M}+".toRegex(), "")
            .lowercase(Locale.ROOT)
        val start = normalized.indexOf("jarvis")
        if (start < 0) return null
        return normalized.substring(start + "jarvis".length).trim().trimStart(',', ':', ';', '-').trim().takeIf { it.isNotEmpty() }
    }
}
