get_filename_component(DYNLEX_PACKAGING_ROOT "${CMAKE_CURRENT_LIST_DIR}/.." ABSOLUTE)

if(WIN32)
    include("${DYNLEX_PACKAGING_ROOT}/cmake/WindowsInstallerUpgradeCodes.cmake")
    dynlex_read_windows_installer_upgrade_codes(
        "${DYNLEX_PACKAGING_ROOT}/metadata/WINDOWS_INSTALLER_UPGRADE_CODES"
    )

    set(CPACK_GENERATOR "WIX;ZIP")
    set(CPACK_WIX_UPGRADE_GUID "${DYNLEX_WINDOWS_STABLE_UPGRADE_CODE}")
    set(CPACK_WIX_PATCH_FILE "${DYNLEX_PACKAGING_ROOT}/cmake/windows-installer-upgrades.xml")
    list(APPEND CPACK_WIX_CANDLE_EXTRA_FLAGS
        "-dDYNLEX_LEGACY_UPGRADE_CODE=${DYNLEX_WINDOWS_LEGACY_UPGRADE_CODE}"
    )
elseif(APPLE)
    set(CPACK_GENERATOR "productbuild;TGZ")
else()
    set(CPACK_GENERATOR "DEB;TGZ")
endif()
set(CPACK_PACKAGE_NAME "dynlex")
set(CPACK_PACKAGE_VERSION "${PROJECT_VERSION}")
set(CPACK_PROJECT_CONFIG_FILE "${DYNLEX_PACKAGING_ROOT}/cmake/CPackCalendarVersion.cmake")
set(CPACK_PACKAGE_DESCRIPTION_SUMMARY "DynLex — a natural-language-like programming language")
set(CPACK_PACKAGE_CONTACT "DynLex maintainers <maintainers@dynlex.org>")
set(CPACK_PACKAGE_VENDOR "DynLex")
set(CPACK_PACKAGE_HOMEPAGE_URL "https://dynlex.com")
set(CPACK_DEBIAN_PACKAGE_SHLIBDEPS ON)
set(CPACK_DEBIAN_PACKAGE_DEPENDS
    "binutils, build-essential, clang, libc6-dev, libfreetype-dev, libglfw3-dev, libvulkan-dev"
)
set(CPACK_DEBIAN_PACKAGE_SECTION "devel")
include(CPack)
