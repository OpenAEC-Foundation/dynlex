#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
. "$SCRIPT_DIR/llvm_toolchain.sh"

CLANG_VERSION="$DYNLEX_LLVM_BOOTSTRAP_CLANG_VERSION"
RUST_TOOLCHAIN_FILE="$SCRIPT_DIR/../tools/wgsl-translator/rust-toolchain.toml"
if [[ ! -f "$RUST_TOOLCHAIN_FILE" ]]; then
    echo "Error: WebGPU translator toolchain definition is missing: $RUST_TOOLCHAIN_FILE" >&2
    exit 1
fi
RUST_VERSION="$(sed -n 's/^channel = "\([^"]*\)"$/\1/p' "$RUST_TOOLCHAIN_FILE")"
RUST_PROFILE="$(sed -n 's/^profile = "\([^"]*\)"$/\1/p' "$RUST_TOOLCHAIN_FILE")"
RUST_WASM_TARGET="$(sed -n 's/^targets = \["\([^"]*\)"\]$/\1/p' "$RUST_TOOLCHAIN_FILE")"
for rust_setting in "$RUST_VERSION" "$RUST_PROFILE" "$RUST_WASM_TARGET"; do
    if [[ -z "$rust_setting" || "$rust_setting" == *$'\n'* ]]; then
        echo "Error: WebGPU translator toolchain definition has missing or duplicate settings." >&2
        exit 1
    fi
done

if [ "$#" -ne 0 ]; then
    echo "Usage: $0" >&2
    exit 2
fi

require_sudo() {
    if ! command -v sudo >/dev/null 2>&1; then
        echo "Error: sudo is required for system package installation."
        exit 1
    fi
}

install_optional_mcp_server() {
    if command -v go >/dev/null 2>&1; then
        echo "Installing optional MCP language server..."
        go install github.com/isaacphi/mcp-language-server@latest || echo "Warning: optional MCP language server install failed"
    else
        echo "Skipping optional MCP language server install (go not found)"
    fi
}

install_webgpu_rust_toolchain() {
    local rustup_command
    if command -v rustup >/dev/null 2>&1; then
        rustup_command="$(command -v rustup)"
    elif command -v rustup-init >/dev/null 2>&1; then
        rustup-init -y --no-modify-path --profile minimal --default-toolchain none
        rustup_command="${CARGO_HOME:-$HOME/.cargo}/bin/rustup"
        if [[ ! -x "$rustup_command" ]]; then
            echo "Error: rustup-init did not install rustup at $rustup_command" >&2
            exit 1
        fi
    else
        echo "Error: rustup is required to install the pinned WebGPU translator toolchain." >&2
        exit 1
    fi

    "$rustup_command" toolchain install "$RUST_VERSION" \
        --profile "$RUST_PROFILE" \
        --target "$RUST_WASM_TARGET"
    local rustup_bin
    rustup_bin="$(dirname "$rustup_command")"
    if [[ -n "${GITHUB_PATH:-}" ]]; then
        printf '%s\n' "$rustup_bin" >> "$GITHUB_PATH"
    fi
}

install_linux_deps() {
    if command -v apt-get >/dev/null 2>&1; then
        require_sudo
        sudo apt-get update
        sudo apt-get install -y \
            "clang-$CLANG_VERSION" \
            "clangd-$CLANG_VERSION" \
            "clang-format-$CLANG_VERSION" \
            "clang-tidy-$CLANG_VERSION" \
            binutils \
            libfreetype-dev \
            libglfw3-dev \
            libvulkan-dev \
            mesa-vulkan-drivers \
            nlohmann-json3-dev \
            spirv-tools \
            xvfb \
            rustup \
            ccache \
            cmake \
            ninja-build \
            git \
            python3 \
            nodejs \
            npm \
            golang-go
        return
    fi

    if command -v dnf >/dev/null 2>&1; then
        require_sudo
        sudo dnf install -y \
            clang \
            clang-tools-extra \
            binutils \
            freetype-devel \
            glfw-devel \
            json-devel \
            mesa-vulkan-drivers \
            spirv-tools \
            vulkan-loader-devel \
            xorg-x11-server-Xvfb \
            rustup \
            ccache \
            cmake \
            ninja-build \
            git \
            python3 \
            nodejs \
            npm \
            golang
        return
    fi

    if command -v pacman >/dev/null 2>&1; then
        require_sudo
        echo "Arch Linux requires a full system upgrade before installing DynLex build dependencies."
        sudo pacman -Syu --needed --noconfirm \
            clang \
            freetype2 \
            glfw \
            vulkan-headers \
            vulkan-icd-loader \
            vulkan-swrast \
            binutils \
            nlohmann-json \
            spirv-tools \
            xorg-server-xvfb \
            rustup \
            ccache \
            cmake \
            ninja \
            git \
            python \
            nodejs \
            npm \
            go
        return
    fi

    if command -v zypper >/dev/null 2>&1; then
        require_sudo
        sudo zypper --non-interactive refresh
        sudo zypper --non-interactive install \
            clang \
            clang-tools \
            binutils \
            freetype2-devel \
            libglfw-devel \
            libvulkan_lvp \
            spirv-tools \
            vulkan-devel \
            xorg-x11-server-Xvfb \
            nlohmann_json-devel \
            rustup \
            ccache \
            cmake \
            ninja \
            git \
            python3 \
            nodejs \
            npm \
            go
        return
    fi

    echo "Error: unsupported Linux package manager. Supported: apt, dnf, pacman, zypper."
    exit 1
}

install_macos_deps() {
    if ! command -v brew >/dev/null 2>&1; then
        echo "Error: Homebrew is required on macOS. Install from https://brew.sh first."
        exit 1
    fi

    brew update
    local bootstrap_cc="${DYNLEX_LLVM_BOOTSTRAP_CC:-}"
    local bootstrap_cxx="${DYNLEX_LLVM_BOOTSTRAP_CXX:-}"
    if [[ -n "$bootstrap_cc" || -n "$bootstrap_cxx" ]]; then
        dynlex_resolve_bootstrap_compilers
        bootstrap_cc="$DYNLEX_LLVM_BOOTSTRAP_CC"
        bootstrap_cxx="$DYNLEX_LLVM_BOOTSTRAP_CXX"
    else
        local compiler_name compiler_cxx_name compiler_major
        for compiler_name in "clang-$CLANG_VERSION" clang; do
            compiler_cxx_name="${compiler_name/clang/clang++}"
            if command -v "$compiler_name" >/dev/null 2>&1 && command -v "$compiler_cxx_name" >/dev/null 2>&1; then
                compiler_major="$("$compiler_name" --version | sed -n '1 s/.*clang version \([0-9][0-9]*\).*/\1/p')"
                if [[ -n "$compiler_major" && "$compiler_major" -ge "$CLANG_VERSION" ]]; then
                    bootstrap_cc="$(command -v "$compiler_name")"
                    bootstrap_cxx="$(command -v "$compiler_cxx_name")"
                    break
                fi
            fi
        done
    fi

    local missing_formulas=()
    local formula
    local formulas=(nlohmann-json freetype glfw vulkan-loader molten-vk)
    local rustup_directory=""
    if command -v rustup >/dev/null 2>&1; then
        rustup_directory="$(dirname "$(command -v rustup)")"
    else
        formulas+=(rustup)
    fi
    formulas+=(spirv-tools)
    for formula in "${formulas[@]}"; do
        if ! brew list --formula --versions "$formula" >/dev/null 2>&1; then
            missing_formulas+=("$formula")
        fi
    done

    local tool_formulas=(
        cmake cmake
        ninja ninja
        git git
        node node
        go go
    )
    local index
    local tool
    for ((index = 0; index < ${#tool_formulas[@]}; index += 2)); do
        tool="${tool_formulas[index]}"
        formula="${tool_formulas[index + 1]}"
        if ! command -v "$tool" >/dev/null 2>&1; then
            missing_formulas+=("$formula")
        fi
    done

    if [ ${#missing_formulas[@]} -gt 0 ]; then
        HOMEBREW_NO_INSTALL_UPGRADE=1 brew install "${missing_formulas[@]}"
    fi
    if [[ -z "$bootstrap_cc" ]]; then
        local bootstrap_prefix
        if brew list --formula --versions "llvm@$CLANG_VERSION" >/dev/null 2>&1; then
            bootstrap_prefix="$(brew --prefix "llvm@$CLANG_VERSION")"
        else
            bootstrap_prefix="$(node "$SCRIPT_DIR/install-macos-bootstrap.mjs" "$(uname -m)" "$DYNLEX_LLVM_CACHE_DIR/bootstrap")"
        fi
        bootstrap_cc="$bootstrap_prefix/bin/clang"
        bootstrap_cxx="$bootstrap_prefix/bin/clang++"
    fi
    DYNLEX_LLVM_BOOTSTRAP_CC="$bootstrap_cc"
    DYNLEX_LLVM_BOOTSTRAP_CXX="$bootstrap_cxx"
    dynlex_resolve_bootstrap_compilers
    export DYNLEX_LLVM_BOOTSTRAP_CC DYNLEX_LLVM_BOOTSTRAP_CXX
    local bootstrap_directory="$(dirname "$DYNLEX_LLVM_BOOTSTRAP_CC")"
    if [[ -z "$rustup_directory" ]]; then
        rustup_directory="$(brew --prefix rustup)/bin"
    fi
    export PATH="$bootstrap_directory:$rustup_directory:$PATH"

    BREW_LIBRARY_PATH="$(brew --prefix glfw)/lib:$(brew --prefix freetype)/lib:$(brew --prefix vulkan-loader)/lib:$(brew --prefix)/lib${LIBRARY_PATH:+:$LIBRARY_PATH}"
    export LIBRARY_PATH="$BREW_LIBRARY_PATH"
    if [ -n "${GITHUB_PATH:-}" ]; then
        printf '%s\n' "$bootstrap_directory" >> "$GITHUB_PATH"
    fi
    if [ -n "${GITHUB_ENV:-}" ]; then
        printf 'LIBRARY_PATH=%s\n' "$BREW_LIBRARY_PATH" >> "$GITHUB_ENV"
        printf 'DYNLEX_LLVM_BOOTSTRAP_CC=%s\nDYNLEX_LLVM_BOOTSTRAP_CXX=%s\n' \
            "$DYNLEX_LLVM_BOOTSTRAP_CC" "$DYNLEX_LLVM_BOOTSTRAP_CXX" >> "$GITHUB_ENV"
    fi

    echo ""
    echo "Add LLVM and Rust tools to PATH for this shell before building:"
    echo "  export PATH=\"$bootstrap_directory:$rustup_directory:\$PATH\""
    printf '  export DYNLEX_LLVM_BOOTSTRAP_CC=%q\n  export DYNLEX_LLVM_BOOTSTRAP_CXX=%q\n' \
        "$DYNLEX_LLVM_BOOTSTRAP_CC" "$DYNLEX_LLVM_BOOTSTRAP_CXX"
    echo "  export LIBRARY_PATH=\"$BREW_LIBRARY_PATH\""
    echo ""
    echo "Or add it permanently in your shell rc file."
}

main() {
    echo "Installing DynLex build dependencies..."
    echo "Bootstrap Clang version: $CLANG_VERSION"

    case "$(uname -s)" in
    Linux)
        install_linux_deps
        ;;
    Darwin)
        install_macos_deps
        ;;
    *)
        echo "Error: unsupported OS for install.sh. Use scripts/install.ps1 on Windows."
        exit 1
        ;;
    esac

    install_webgpu_rust_toolchain
    install_optional_mcp_server

    echo ""
    echo "Installation complete."
    echo "Build with: ./scripts/build.sh"
}

main "$@"
