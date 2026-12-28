package com.titan.companion.core

data class VoiceCandidate(
    val name: String,
    val language: String,
    val country: String,
    val networkRequired: Boolean
)

data class VoiceChoice(
    val name: String?,
    val maleVoiceInstalled: Boolean,
    val pitch: Float,
    val speechRate: Float
)

/**
 * Picks a male pt-BR TTS voice when one is installed.
 * Pure Kotlin so JVM unit tests can cover the ranking.
 */
object JarvisVoiceSelector {
    const val MALE_PITCH = 0.98f
    const val MALE_RATE = 1.08f
    const val FEMALE_FALLBACK_PITCH = 0.96f
    const val FEMALE_FALLBACK_RATE = 1.08f
    const val PREF_VOICE = "jarvis_tts_voice"

    private val preferredMaleIds = listOf(
        "pt-br-x-ptd-local",
        "pt-br-x-ptd-network",
        "pt-br-x-pte-local",
        "pt-br-x-pte-network"
    )

    private val maleHints = listOf(
        "male", "masculin", "ptd", "pte", "antonio", "fabio", "julio", "donato", "nicolau", "m01", "m02"
    )

    private val femaleHints = listOf(
        "afs", "ptb", "ptc", "ptf", "female", "feminin", "francisca", "thalita", "brenda", "f00", "f01"
    )

    fun isPortugueseBrazil(voice: VoiceCandidate): Boolean {
        val lang = voice.language.lowercase()
        val country = voice.country.lowercase()
        val name = voice.name.lowercase()
        if (lang == "pt" && (country == "br" || country.isBlank())) return true
        if (lang.startsWith("pt") && country == "br") return true
        return name.contains("pt-br") || name.contains("pt_br")
    }

    fun isFemale(voice: VoiceCandidate): Boolean {
        val name = voice.name.lowercase()
        if (preferredMaleIds.any { name == it || name.contains(it) }) return false
        return femaleHints.any { hint ->
            if (hint.length <= 3) {
                Regex("(?:^|[^a-z])" + Regex.escape(hint) + "(?:[^a-z]|$)").containsMatchIn(name) || name.contains("-" + hint) || name.contains("_" + hint)
            } else {
                name.contains(hint)
            }
        }
    }

    fun isMale(voice: VoiceCandidate): Boolean {
        if (isFemale(voice)) return false
        val name = voice.name.lowercase()
        if (preferredMaleIds.any { name.contains(it) }) return true
        return maleHints.any { name.contains(it) }
    }

    fun portugueseVoices(voices: List<VoiceCandidate>): List<VoiceCandidate> {
        return voices.filter { isPortugueseBrazil(it) }.sortedBy { it.name.lowercase() }
    }

    fun pickBestMalePtBrVoice(voices: List<VoiceCandidate>, preferredName: String? = null): VoiceChoice {
        val pt = portugueseVoices(voices)
        val preferred = preferredName?.trim().orEmpty()
        if (preferred.isNotEmpty()) {
            val chosen = pt.firstOrNull { it.name.equals(preferred, ignoreCase = true) }
            if (chosen != null) {
                val male = isMale(chosen)
                return VoiceChoice(
                    name = chosen.name,
                    maleVoiceInstalled = pt.any { isMale(it) },
                    pitch = if (male) MALE_PITCH else FEMALE_FALLBACK_PITCH,
                    speechRate = if (male) MALE_RATE else FEMALE_FALLBACK_RATE
                )
            }
        }
        val males = pt.filter { isMale(it) }
        if (males.isNotEmpty()) {
            val ranked = males.sortedWith(
                compareBy<VoiceCandidate> { candidate ->
                    val name = candidate.name.lowercase()
                    val idx = preferredMaleIds.indexOfFirst { name.contains(it) }
                    if (idx >= 0) idx else preferredMaleIds.size
                }.thenBy { if (!it.networkRequired && it.name.lowercase().contains("local")) 0 else if (!it.networkRequired) 1 else 2 }
                    .thenBy { it.name.lowercase() }
            )
            return VoiceChoice(ranked.first().name, true, MALE_PITCH, MALE_RATE)
        }
        val fallback = pt.firstOrNull { !it.networkRequired } ?: pt.firstOrNull()
        return VoiceChoice(
            name = fallback?.name,
            maleVoiceInstalled = false,
            pitch = FEMALE_FALLBACK_PITCH,
            speechRate = FEMALE_FALLBACK_RATE
        )
    }

    fun nextVoiceName(voices: List<VoiceCandidate>, currentName: String?): String? {
        val pt = portugueseVoices(voices)
        if (pt.isEmpty()) return null
        val index = pt.indexOfFirst { it.name.equals(currentName, ignoreCase = true) }
        val next = if (index < 0) 0 else (index + 1) % pt.size
        return pt[next].name
    }
}
