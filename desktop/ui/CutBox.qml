import QtQuick
import QtQuick.Shapes
import org.kde.kirigami as Kirigami

// The shape of ZorvakOS: a flat box with its top right and bottom left corner cut.
Item {
    id: box

    property color color: Kirigami.Theme.backgroundColor
    property color lineColor: "transparent"
    property real lineWidth: 1.5
    property real cut: 12
    readonly property real inset: lineColor.a > 0 ? lineWidth / 2 : 0

    Shape {
        anchors.fill: parent

        ShapePath {
            fillColor: box.color
            strokeColor: box.lineColor
            strokeWidth: box.lineColor.a > 0 ? box.lineWidth : -1
            joinStyle: ShapePath.MiterJoin
            startX: box.inset; startY: box.inset
            PathLine { x: box.width - box.cut; y: box.inset }
            PathLine { x: box.width - box.inset; y: box.cut }
            PathLine { x: box.width - box.inset; y: box.height - box.inset }
            PathLine { x: box.cut; y: box.height - box.inset }
            PathLine { x: box.inset; y: box.height - box.cut }
            PathLine { x: box.inset; y: box.inset }
        }
    }
}
