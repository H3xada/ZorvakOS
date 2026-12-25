import QtQuick
import org.kde.kirigami as Kirigami

Rectangle {
    implicitHeight: 1
    color: Kirigami.ColorUtils.linearInterpolation(Kirigami.Theme.backgroundColor, Kirigami.Theme.textColor, 0.14)
}
