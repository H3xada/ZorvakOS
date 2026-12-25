# bazzite for AMD and Intel graphics, bazzite-nvidia-open for NVIDIA
ARG BASE_IMAGE=ghcr.io/ublue-os/bazzite:stable

# The program that reads Windows programs from the inside
FROM quay.io/fedora/fedora:45 AS windows
# Fedora's servers fail to answer now and then, hence the second try.
RUN dnf5 install -y mingw64-gcc || { sleep 30; dnf5 install -y mingw64-gcc; }
COPY windows /windows
RUN x86_64-w64-mingw32-gcc -O2 -Wall -Wextra -Werror -s -o /look.exe /windows/look.c

# The editor's plugin that agents reach open files through, and the part of the
# files app that runs inside Dolphin. Built on the system they go into, because Qt
# refuses plugins made for a newer Qt than its own.
FROM ${BASE_IMAGE} AS editor
COPY build_files/build-editor.sh /build-editor.sh
COPY editor /editor
RUN /build-editor.sh

FROM ${BASE_IMAGE} AS files
COPY build_files/build-files.sh /build-files.sh
COPY files /files
RUN /build-files.sh

# The compiled parts of the ZorvakOS desktop
FROM ${BASE_IMAGE} AS desktop
COPY build_files/build-desktop.sh /build-desktop.sh
COPY desktop /desktop
RUN /build-desktop.sh

# The Settings, Store, Skills and Time machine apps
FROM quay.io/fedora/fedora:45 AS apps
RUN packages="cmake gcc-c++ ninja-build qt6-qtdeclarative-devel"; \
    dnf5 install -y $packages || { sleep 30; dnf5 install -y $packages; }
COPY apps /apps
RUN cmake -S /apps -B /build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr && \
    cmake --build /build && DESTDIR=/out cmake --install /build

# llama.cpp, which runs open AI models
FROM quay.io/fedora/fedora:45 AS llama
COPY build_files/build-llama.sh /build-llama.sh
RUN /build-llama.sh

# Allow build scripts to be referenced without being copied into the final image
FROM scratch AS ctx
COPY build_files /
COPY system_files /system_files
COPY skills /skills
COPY agentd /agentd
COPY --from=windows /look.exe /look.exe
COPY --from=editor /zorvakagents.so /zorvakagents.so
COPY --from=files /zorvakfiles.so /zorvakfiles.so
COPY --from=desktop /out /desktop
COPY --from=apps /out /apps
COPY --from=llama /zorvak-llama /zorvak-llama

# Base Image
FROM ${BASE_IMAGE}

### [IM]MUTABLE /opt
## Some bootable images, like Fedora, have /opt symlinked to /var/opt, in order to
## make it mutable/writable for users. However, some packages write files to this directory,
## thus its contents might be wiped out when bootc deploys an image, making it troublesome for
## some packages. Eg, google-chrome, docker-desktop.
##
## Uncomment the following line if one desires to make /opt immutable and be able to be used
## by the package manager.

# RUN rm /opt && mkdir /opt

### MODIFICATIONS
## make modifications desired in your image and install packages by modifying the build.sh script
## the following RUN directive does all the things required to run "build.sh" as recommended.

RUN --mount=type=bind,from=ctx,source=/,target=/ctx \
    --mount=type=cache,dst=/var/cache \
    --mount=type=cache,dst=/var/log \
    --mount=type=tmpfs,dst=/tmp \
    /ctx/build.sh

### LINTING
## Verify final image and contents are correct.
RUN bootc container lint
