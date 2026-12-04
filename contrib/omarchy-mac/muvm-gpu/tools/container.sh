# sourced: start (or create) the Arch Linux ARM build container $NAME with $OUT at /out and the shared ccache.
if container list -a 2>/dev/null | grep -q "^$NAME "; then
  container start "$NAME" >/dev/null 2>&1 || true
else
  container run -d --cap-add ALL --name "$NAME" -m "${KB_MEM:-24g}" -c "${KB_CPUS:-8}" -v "$OUT:/out" \
    -v /Volumes/m5pro/bench/.ccache:/ccache menci/archlinuxarm:base-devel sleep infinity >/dev/null
  container exec "$NAME" bash -c '
    sed -i "/^\[options\]/a DisableSandbox" /etc/pacman.conf
    pacman-key --init >/dev/null; pacman-key --populate archlinuxarm >/dev/null; pacman -Syu --noconfirm --needed >/dev/null
    pacman -S --noconfirm --needed git meson ninja python-mako python-yaml python-packaging python-ply rust rust-bindgen \
      clang llvm libclc spirv-llvm-translator spirv-tools cbindgen glslang libdrm expat libglvnd libx11 libxcb libxext \
      libxfixes libxrandr libxshmfence libxxf86vm wayland wayland-protocols vulkan-headers vulkan-icd-loader \
      libdisplay-info lm_sensors zlib zstd xcb-util-keysyms bison flex ccache rsync libepoxy mesa python-pyaml >/dev/null'
fi
