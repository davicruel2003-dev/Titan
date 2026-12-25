package ai.titanvision.app

import android.content.Context
import org.json.JSONArray

class JarvisMemory(context: Context) {
    private val preferences = context.getSharedPreferences("titan_jarvis_memory", Context.MODE_PRIVATE)

    fun remember(note: String) {
        val value = note.trim()
        if (value.isEmpty()) return
        val entries = readList(KEY_MEMORIES).toMutableList()
        entries.add(value)
        writeList(KEY_MEMORIES, entries.takeLast(MAX_ENTRIES))
    }

    fun memories(): List<String> = readList(KEY_MEMORIES)

    fun addTask(task: String) {
        val value = task.trim()
        if (value.isEmpty()) return
        val entries = readList(KEY_TASKS).toMutableList()
        entries.add(value)
        writeList(KEY_TASKS, entries.takeLast(MAX_ENTRIES))
    }

    fun tasks(): List<String> = readList(KEY_TASKS)

    private fun readList(key: String): List<String> {
        val raw = preferences.getString(key, "[]") ?: "[]"
        return runCatching {
            val json = JSONArray(raw)
            List(json.length()) { index -> json.optString(index) }.filter { it.isNotBlank() }
        }.getOrDefault(emptyList())
    }

    private fun writeList(key: String, values: List<String>) {
        val json = JSONArray()
        values.forEach { value -> json.put(value) }
        preferences.edit().putString(key, json.toString()).apply()
    }

    companion object {
        private const val KEY_MEMORIES = "memories"
        private const val KEY_TASKS = "tasks"
        private const val MAX_ENTRIES = 100
    }
}
