// The shape of ZorvakOS: square, with the top right and bottom left corner cut off.
import QtQuick
import QtQuick.Shapes
import org.kde.kirigami as Kirigami

Shape {
    id: box

    property real cut: 12
    property color fill: "transparent"
    property color line: Kirigami.ColorUtils.linearInterpolation(Kirigami.Theme.backgroundColor, Kirigami.Theme.textColor, 0.18)
    property real thick: 1.5
    readonly property real edge: thick / 2

    preferredRendererType: Shape.CurveRenderer

    ShapePath {
        fillColor: box.fill
        strokeColor: box.thick > 0 ? box.line : "transparent"
        strokeWidth: box.thick
        joinStyle: ShapePath.MiterJoin
        startX: box.edge
        startY: box.edge

        PathLine { x: box.width - box.cut; y: box.edge }
        PathLine { x: box.width - box.edge; y: box.cut }
        PathLine { x: box.width - box.edge; y: box.height - box.edge }
        PathLine { x: box.cut; y: box.height - box.edge }
        PathLine { x: box.edge; y: box.height - box.cut }
        PathLine { x: box.edge; y: box.edge }
    }
}
