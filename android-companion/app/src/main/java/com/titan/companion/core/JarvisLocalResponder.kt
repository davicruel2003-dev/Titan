package com.titan.companion.core

/**
 * PROPOSTA (não compilada) — GB-157.
 *
 * Instant offline replies for greetings and listening checks.
 * Market and trading questions return null so the caller can use /api/ultron/chat.
 *
 * Mudanças em relação ao commit 720edc5:
 * - WAKE_REPLY passa a ser "Olá, Jeff. O que vamos fazer?" (pedido do usuário).
 * - Respostas variadas: cada categoria tem uma lista e um contador rotativo, então
 *   a mesma pergunta repetida não recebe sempre a mesma frase.
 * - Novas intenções de encerramento de conversa ("tchau", "encerrar conversa"...),
 *   consultadas por UltronVoiceService via isEndConversation().
 * - O teste existente compara replyFor("Jarvis", null) com a constante WAKE_REPLY,
 *   portanto continua passando; nenhum literal de teste existente foi alterado.
 */
object JarvisLocalResponder {
    const val WAKE_REPLY = "Olá, Jeff. O que vamos fazer?"
    const val USER_NAME = "Jeff"

    private val counters = HashMap<String, Int>()

    @Synchronized
    private fun pick(key: String, options: List<String>): String {
        val index = counters[key] ?: 0
        counters[key] = (index + 1) % options.size
        return options[index]
    }

    /** Reinicia a rotação (útil em testes determinísticos). */
    @Synchronized
    fun resetRotation() {
        counters.clear()
    }

    fun isEndConversation(text: String?): Boolean {
        val raw = text?.trim().orEmpty()
        if (raw.isEmpty()) return false
        val payload = if (UltronWakeWord.containsWakeWord(raw)) UltronWakeWord.stripWakeWord(raw) else raw
        val n = UltronWakeWord.normalize(payload.ifBlank { raw })
        if (looksLikeMarketQuestion(n)) return false
        return containsAny(
            n,
            "tchau", "ate logo", "até logo", "encerrar conversa", "encerra a conversa",
            "pode descansar", "fim da conversa", "obrigado jarvis", "era so isso", "era só isso",
            "pode parar de ouvir"
        ) || n == "obrigado" || n == "valeu"
    }

    fun endConversationReply(): String = pick(
        "end",
        listOf(
            "À disposição, Jeff. É só me chamar.",
            "Certo, Jeff. Estarei por aqui quando precisar.",
            "Encerrando por agora, Jeff. Até logo."
        )
    )

    fun replyFor(text: String?, lastReply: String?): String? {
        val raw = text?.trim().orEmpty()
        if (raw.isEmpty()) return null
        val payload = if (UltronWakeWord.containsWakeWord(raw)) UltronWakeWord.stripWakeWord(raw) else raw
        val n = UltronWakeWord.normalize(payload.ifBlank { raw })
        if (looksLikeMarketQuestion(n)) return null

        if (UltronWakeWord.isWakeOnly(raw) || n.isBlank()) return WAKE_REPLY

        if (isEndConversation(raw)) return endConversationReply()

        if (containsAny(n, "nao entendi", "não entendi", "repete", "repita", "de novo")) {
            val previous = lastReply?.trim().orEmpty()
            return if (previous.isNotEmpty()) previous else "Pode repetir, Jeff?"
        }
        if (containsAny(n, "quem e voce", "quem é você", "quem e vc", "qual e o seu nome", "seu nome")) {
            return pick(
                "who",
                listOf(
                    "Eu sou o Jarvis, assistente do TITAN, senhor.",
                    "Jarvis, seu assistente pessoal no TITAN, Jeff.",
                    "Sou o Jarvis. Cuido das suas consultas e do acompanhamento do TITAN."
                )
            )
        }
        if (containsAny(n, "voce ta me escutando", "voce esta me escutando", "ta me escutando", "esta me escutando", "ta me ouvindo", "esta me ouvindo", "voce ta me ouvindo", "voce esta me ouvindo", "me escuta", "me ouve")) {
            return pick(
                "listen",
                listOf(
                    "Sim, senhor. Estou escutando.",
                    "Estou ouvindo, Jeff. Pode falar.",
                    "Sim, Jeff. Todos os sistemas de escuta estão ativos."
                )
            )
        }
        if (containsAny(n, "tudo bem", "como voce esta", "como vai")) {
            return pick(
                "howareyou",
                listOf(
                    "Tudo bem, senhor. Estou pronto.",
                    "Operando normalmente, Jeff. E com você?",
                    "Tudo em ordem por aqui, Jeff."
                )
            )
        }
        if (n.contains("bom dia")) return "Bom dia, senhor. Estou à disposição."
        if (n.contains("boa tarde")) return "Boa tarde, senhor. Estou à disposição."
        if (n.contains("boa noite")) return "Boa noite, senhor. Estou à disposição."
        if (isGreeting(n)) {
            return pick(
                "hello",
                listOf(
                    "Olá, Jeff. O que vamos fazer?",
                    "Olá, senhor. Estou ouvindo.",
                    "Pois não, Jeff?"
                )
            )
        }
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
