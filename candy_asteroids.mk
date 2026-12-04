#
# SPDX-FileCopyrightText: 2025 The LineageOS Project
# SPDX-License-Identifier: Apache-2.0
#

$(call inherit-product, $(SRC_TARGET_DIR)/product/core_64_bit_only.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/full_base_telephony.mk)

# Default this product to official unless the build environment selects a type.
ifeq ($(strip $(LINEAGE_BUILDTYPE)$(RELEASE_TYPE)),)
LINEAGE_BUILDTYPE := OFFICIAL
endif

# Use the supplied CandyOS animation instead of the shared CAOSP animation.
WITH_LINEAGE_BOOTANIMATION := true

$(call inherit-product, device/nothing/asteroids/device.mk)
$(call inherit-product, vendor/lineage/config/common_full_phone.mk)

-include vendor/candyos-priv/keys/keys.mk

# Precompile core UI apps without bloating the entire ROM.
PRODUCT_DEX_PREOPT_SPEED_APPS += \
    Launcher3QuickStep \
    SystemUI \
    Settings

# hardware/nothing already provides ParanoidGlyph and GlyphAdapter
PRODUCT_SOURCE_ROOT_DIRS += \
    -packages/apps/GlyphAdapter \
    -packages/apps/ParanoidGlyph

PRODUCT_BRAND := Nothing
PRODUCT_DEVICE := asteroids
PRODUCT_MANUFACTURER := Nothing
PRODUCT_MODEL := A059
PRODUCT_NAME := candy_asteroids

PRODUCT_PRODUCT_PROPERTIES += \
    ro.candy.display.version="CandyOS AOSP $(LINEAGE_DISPLAY_VERSION)"

PRODUCT_GMS_CLIENTID_BASE := android-nothing

PRODUCT_BUILD_PROP_OVERRIDES += \
    BuildDesc="Asteroids-user 17 CQ2A.260522.002-CP2A.260605.016 2611061007 release-keys" \
    BuildFingerprint=Nothing/Asteroids/Asteroids:17/CQ2A.260522.002-CP2A.260605.016/2611061007:user/release-keys \
    BuildSystemFingerprint=Nothing/Asteroids/Asteroids:17/CQ2A.260522.002-CP2A.260605.016/2611061007:user/release-keys \
    DeviceName=Asteroids \
    DeviceProduct=Asteroids \
    SystemDevice=Asteroids \
    SystemName=Asteroids
