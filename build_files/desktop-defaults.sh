# The defaults of the ZorvakOS desktop, for every account that did not choose
# something else. Read by build.sh, which says what set_ does: FILE GROUP KEY VALUE.
set_ kdeglobals KDE LookAndFeelPackage org.zorvakos.shadow
set_ kdeglobals KDE widgetStyle Breeze
set_ kdeglobals General ColorScheme Shadow
set_ kdeglobals General AccentColor ""
set_ kdeglobals General font "Inter,10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"
set_ kdeglobals General menuFont "Inter,10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"
set_ kdeglobals General toolBarFont "Inter,10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"
set_ kdeglobals General smallestReadableFont "Inter,9,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"
set_ kdeglobals General fixed "JetBrains Mono,10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"
set_ kdeglobals WM activeFont "Inter,10,-1,5,600,0,0,0,0,0,0,0,0,0,0,1"
set_ kdeglobals Icons Theme Shadow
set_ plasmarc Theme name shadow
set_ plasmashellrc Shell ShellPackage org.zorvakos.shell
set_ ksplashrc KSplash Theme org.zorvakos.shadow
set_ ksplashrc KSplash Engine KSplashQML
set_ kwinrc org.kde.kdecoration2 library org.zorvakos.shadow
set_ kwinrc org.kde.kdecoration2 theme Shadow
# Nothing see-through: it costs graphics power and makes text harder to read.
set_ kwinrc Plugins blurEnabled false
set_ kwinrc Plugins contrastEnabled false
set_ kwinrc Plugins translucencyEnabled false
set_ kwinrc Plugins wobblywindowsEnabled false
set_ kscreenlockerrc Greeter,Wallpaper,org.kde.image,General Image file:///usr/share/wallpapers/ShadowLock/

# Programs read the colours from here, not from the scheme's own file.
while IFS= read -r line; do
    case $line in
    \[*) group=${line#[} group=${group%]} group=${group//][/,} ;;
    *=*) [[ $group == General ]] || set_ kdeglobals "$group" "${line%%=*}" "${line#*=}" ;;
    esac
done < "$SHADOW_COLORS"
