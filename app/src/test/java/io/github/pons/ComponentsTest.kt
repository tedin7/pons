package io.github.pons

import io.github.pons.linux.Components
import io.github.pons.linux.PackageSetup
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ComponentsTest {
    @Test fun rootfsAlwaysComesFirst() {
        assertEquals(Components.ROOTFS, Components.CORE.first())
        assertEquals(Components.ROOTFS, Components.ALL.first())
    }

    @Test fun protonOnlyRequestedForSteamAndGames() {
        assertFalse(Components.PROTON in Components.forProgram("vkcube --wsi xcb"))
        assertFalse(Components.PROTON in Components.forProgram("pons-bench"))
        assertTrue(Components.PROTON in Components.forProgram("pons-steam"))
        assertTrue(Components.PROTON in Components.forProgram("pons-steam -silent"))
        assertTrue(Components.PROTON in Components.forProgram("pons-game 261550"))
        assertTrue(Components.PROTON in Components.forProgram("pons-proton winecfg"))
    }

    @Test fun steamPackagesIncludeWineDependencies() {
        val steamPkgs = PackageSetup.Group.STEAM.packages
        assertTrue("libsdl2-2.0-0" in steamPkgs)
        assertTrue("libfreetype6" in steamPkgs)
        assertTrue("libfontconfig1" in steamPkgs)
        assertTrue("libgnutls30t64" in steamPkgs)
        assertTrue(PackageSetup.Group.STEAM in PackageSetup.groupsFor("pons-proton winecfg"))
    }

    @Test fun allComponentsHaveValidMetadataAndMesaMatchesVersion() {
        val hex64 = Regex("^[0-9a-f]{64}$")
        for (component in Components.ALL) {
            assertTrue(
                "${component.id} sha256 must be 64-char lowercase hex",
                hex64.matches(component.sha256),
            )
            assertTrue(
                "${component.id} sizeBytes must be positive",
                component.sizeBytes > 0L,
            )
        }
        val mesaUrl = Components.MESA.url ?: ""
        assertTrue(
            "MESA url must point to mesa-${Components.MESA.version}-pons.tar.xz",
            mesaUrl.endsWith("mesa-${Components.MESA.version}-pons.tar.xz"),
        )
    }
}
