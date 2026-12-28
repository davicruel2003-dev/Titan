package com.titan.companion.core

/**
 * Pure geometry and singleton bookkeeping for the floating orb.
 * No Android framework types, so JVM unit tests can cover it.
 */
object OrbOverlayMath {
    fun clampPosition(
        x: Int,
        y: Int,
        viewWidth: Int,
        viewHeight: Int,
        screenWidth: Int,
        screenHeight: Int
    ): Pair<Int, Int> {
        val maxX = (screenWidth - viewWidth).coerceAtLeast(0)
        val maxY = (screenHeight - viewHeight).coerceAtLeast(0)
        return Pair(x.coerceIn(0, maxX), y.coerceIn(0, maxY))
    }

    fun dismissZoneCenter(
        screenWidth: Int,
        screenHeight: Int,
        zoneSize: Int,
        bottomMargin: Int
    ): Pair<Float, Float> {
        val cx = screenWidth / 2f
        val cy = screenHeight - bottomMargin - zoneSize / 2f
        return Pair(cx, cy)
    }

    fun isInsideDismissZone(
        orbCenterX: Float,
        orbCenterY: Float,
        zoneCenterX: Float,
        zoneCenterY: Float,
        radius: Float
    ): Boolean {
        if (radius <= 0f) return false
        val dx = orbCenterX - zoneCenterX
        val dy = orbCenterY - zoneCenterY
        return dx * dx + dy * dy <= radius * radius
    }
}

/**
 * Tracks whether the single floating orb and the single dismiss target are attached.
 * A second attach request reuses the existing view instead of creating another one.
 */
object OrbSingletonState {
    @Volatile var orbAttached: Boolean = false
        private set
    @Volatile var dismissAttached: Boolean = false
        private set
    @Volatile var orbAttachCount: Int = 0
        private set
    @Volatile var dismissAttachCount: Int = 0
        private set

    @Synchronized
    fun requestOrbAttach(): Boolean {
        if (orbAttached) return false
        orbAttached = true
        orbAttachCount += 1
        return true
    }

    @Synchronized
    fun requestDismissAttach(): Boolean {
        if (dismissAttached) return false
        dismissAttached = true
        dismissAttachCount += 1
        return true
    }

    @Synchronized
    fun releaseOrb() {
        orbAttached = false
    }

    @Synchronized
    fun releaseDismiss() {
        dismissAttached = false
    }

    @Synchronized
    fun resetForTest() {
        orbAttached = false
        dismissAttached = false
        orbAttachCount = 0
        dismissAttachCount = 0
    }
}
