package com.titan.companion.core

/**
 * Instant offline replies for greetings and listening checks.
 * Market and trading questions return null so the caller can use /api/ultron/chat.
 */
object JarvisLocalResponder {
    const val WAKE_REPLY = "Sim, senhor. Estou ouvindo."

    fun replyFor(text: String?, lastReply: String?): String? {
        val raw = text?.trim().orEmpty()
        if (raw.isEmpty()) return null
        val payload = if (UltronWakeWord.containsWakeWord(raw)) UltronWakeWord.stripWakeWord(raw) else raw
        val n = UltronWakeWord.normalize(payload.ifBlank { raw })
        if (looksLikeMarketQuestion(n)) return null

        if (UltronWakeWord.isWakeOnly(raw) || n.isBlank()) return WAKE_REPLY

        if (containsAny(n, "nao entendi", "não entendi", "repete", "repita", "de novo")) {
            val previous = lastReply?.trim().orEmpty()
            return if (previous.isNotEmpty()) previous else "Pode repetir, senhor?"
        }
        if (containsAny(n, "quem e voce", "quem é você", "quem e vc", "qual e o seu nome", "seu nome")) {
            return "Eu sou o Jarvis, assistente do TITAN, senhor."
        }
        if (containsAny(n, "voce ta me escutando", "voce esta me escutando", "ta me escutando", "esta me escutando", "ta me ouvindo", "esta me ouvindo", "voce ta me ouvindo", "voce esta me ouvindo", "me escuta", "me ouve")) {
            return "Sim, senhor. Estou escutando."
        }
        if (containsAny(n, "tudo bem", "como voce esta", "como vai")) {
            return "Tudo bem, senhor. Estou pronto."
        }
        if (n.contains("bom dia")) return "Bom dia, senhor. Estou à disposição."
        if (n.contains("boa tarde")) return "Boa tarde, senhor. Estou à disposição."
        if (n.contains("boa noite")) return "Boa noite, senhor. Estou à disposição."
        if (isGreeting(n)) return "Olá, senhor. Estou ouvindo."
        return null
    }

    private fun isGreeting(n: String): Boolean {
        val compact = n.replace(Regex("[^a-z ]"), " ").replace(Regex("\\s+"), " ").trim()
        return compact == "alo" || compact == "ola" || compact == "oi" ||
            compact.startsWith("alo ") || compact.startsWith("ola ") || compact.startsWith("oi ")
    }

    private fun looksLikeMarketQuestion(n: String): Boolean {
        return containsAny(
            n,
            "banca", "saldo", "operar", "operacao", "compra", "venda", "ativo", "grafico",
            "mercado", "payout", "candle", "sinal", "entrada", "dolar", "demo", "real"
        )
    }

    private fun containsAny(text: String, vararg needles: String): Boolean {
        return needles.any { text.contains(UltronWakeWord.normalize(it)) }
    }
}
