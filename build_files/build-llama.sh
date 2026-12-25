#!/bin/bash
# Makes llama.cpp, as the folder /zorvak-llama. One build serves every computer:
# it picks the part made for the processor and the graphics card when it starts.
# Vulkan reaches AMD, Intel and NVIDIA cards with the drivers that are there anyway.

set -ouex pipefail

version=v1.2.0
commit=7b923e60af99239b876f33c192b736623ab573cf

packages=(cmake gcc-c++ git ninja-build python3 spirv-headers-devel vulkan-headers vulkan-loader-devel)
dnf5 install -y "${packages[@]}" || { sleep 30; dnf5 install -y "${packages[@]}"; }

git clone --depth 1 --branch "$version" https://github.com/ggml-org/llama.cpp /tmp/llama
[[ $(git -C /tmp/llama rev-parse HEAD) == "$commit" ]]

# shellcheck disable=SC2016
cmake -S /tmp/llama -B /tmp/build -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DGGML_BACKEND_DL=ON -DGGML_NATIVE=OFF -DGGML_CPU_ALL_VARIANTS=ON -DGGML_VULKAN=ON \
    -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_UI=OFF -DLLAMA_OPENSSL=OFF \
    -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON -DCMAKE_INSTALL_RPATH='$ORIGIN'
cmake --build /tmp/build --target llama-server

mkdir /zorvak-llama
cp -a /tmp/build/bin/llama-server /tmp/build/bin/*.so* /zorvak-llama/
cp /tmp/llama/LICENSE /zorvak-llama/
strip /zorvak-llama/llama-server /zorvak-llama/*.so
/zorvak-llama/llama-server --version
du -sh /zorvak-llama
