// The window frames of ZorvakOS. They run inside KWin, so they do as little as
// possible: flat colours, one cut corner, no shadow and no animation.

#include "agentfeed.h"

#include <KDecoration3/DecoratedWindow>
#include <KDecoration3/Decoration>
#include <KDecoration3/DecorationButton>
#include <KDecoration3/DecorationButtonGroup>
#include <KDecoration3/DecorationSettings>
#include <KPluginFactory>

#include <QCoreApplication>
#include <QIcon>
#include <QPainter>
#include <QPainterPath>

using namespace KDecoration3;

namespace
{
constexpr qreal Title = 36;
constexpr qreal Edge = 3; // always there, so a window does not move when an agent comes and goes
constexpr qreal Line = 1.5;
constexpr qreal Cut = 16;
constexpr qreal ButtonSize = 34;

const QColor Grey(0x2d, 0x2d, 0x33);
const QColor Red(0xe5, 0x13, 0x2b);
const QColor RedText(0xff, 0x4a, 0x5c);
const QColor Raised(0x2a, 0x2a, 0x30);

// One connection to agentd for all windows.
AgentFeed *feed()
{
    static auto *shared = new AgentFeed(QCoreApplication::instance());
    return shared;
}
}

class Button : public DecorationButton
{
    Q_OBJECT

public:
    static DecorationButton *create(DecorationButtonType type, Decoration *decoration, QObject *parent)
    {
        return new Button(type, decoration, parent);
    }

    Button(DecorationButtonType type, Decoration *decoration, QObject *parent)
        : DecorationButton(type, decoration, parent)
    {
        const auto *window = decoration->window();
        setGeometry(QRectF(0, 0, ButtonSize, Title));
        if (type == DecorationButtonType::Close) {
            setVisible(window->isCloseable());
            connect(window, &DecoratedWindow::closeableChanged, this, &Button::setVisible);
        } else if (type == DecorationButtonType::Maximize) {
            setVisible(window->isMaximizeable());
            connect(window, &DecoratedWindow::maximizeableChanged, this, &Button::setVisible);
        } else if (type == DecorationButtonType::Minimize) {
            setVisible(window->isMinimizeable());
            connect(window, &DecoratedWindow::minimizeableChanged, this, &Button::setVisible);
        } else if (type == DecorationButtonType::ContextHelp) {
            setVisible(window->providesContextHelp());
            connect(window, &DecoratedWindow::providesContextHelpChanged, this, &Button::setVisible);
        } else if (type == DecorationButtonType::Menu) {
            connect(window, &DecoratedWindow::iconChanged, this, [this] {
                update();
            });
        }
    }

    void paint(QPainter *painter, const QRectF &) override
    {
        if (!isVisible()) {
            return;
        }
        const auto *window = decoration()->window();
        const QRectF box = geometry();
        const QPointF c = box.center();
        painter->save();
        painter->setRenderHint(QPainter::Antialiasing);
        if (type() == DecorationButtonType::Menu) {
            const QRectF place(c.x() - 9, c.y() - 9, 18, 18);
            window->icon().paint(painter, place.toRect());
            painter->restore();
            return;
        }
        QColor ink = window->color(window->isActive() ? ColorGroup::Active : ColorGroup::Inactive, ColorRole::Foreground);
        if (isHovered() || isPressed() || (isChecked() && type() != DecorationButtonType::Maximize)) {
            const bool close = type() == DecorationButtonType::Close;
            painter->fillRect(QRectF(c.x() - 13, c.y() - 13, 26, 26), close ? Red : Raised);
            ink = Qt::white;
        }
        painter->setPen(QPen(ink, Line, Qt::SolidLine, Qt::SquareCap, Qt::MiterJoin));
        painter->translate(c);
        switch (type()) {
        case DecorationButtonType::Close:
            painter->drawLine(QPointF(-5, -5), QPointF(5, 5));
            painter->drawLine(QPointF(5, -5), QPointF(-5, 5));
            break;
        case DecorationButtonType::Maximize:
            if (isChecked()) {
                painter->drawRect(QRectF(-5, -2, 7, 7));
                painter->drawPolyline(QPolygonF{{-2, -5}, {5, -5}, {5, 2}});
            } else {
                painter->drawRect(QRectF(-5, -5, 10, 10));
            }
            break;
        case DecorationButtonType::Minimize:
            painter->drawLine(QPointF(-5, 1), QPointF(5, 1));
            break;
        case DecorationButtonType::KeepAbove:
            painter->drawPolyline(QPolygonF{{-5, 3}, {0, -2}, {5, 3}});
            break;
        case DecorationButtonType::KeepBelow:
            painter->drawPolyline(QPolygonF{{-5, -2}, {0, 3}, {5, -2}});
            break;
        case DecorationButtonType::Shade:
            painter->drawLine(QPointF(-5, -4), QPointF(5, -4));
            painter->drawPolyline(QPolygonF{{-4, 4}, {0, 0}, {4, 4}});
            break;
        case DecorationButtonType::OnAllDesktops:
            painter->drawEllipse(QPointF(0, 0), 3, 3);
            break;
        case DecorationButtonType::ApplicationMenu:
            for (const int y : {-4, 0, 4}) {
                painter->drawLine(QPointF(-5, y), QPointF(5, y));
            }
            break;
        case DecorationButtonType::ContextHelp:
            painter->drawText(QRectF(-8, -9, 16, 18), Qt::AlignCenter, QStringLiteral("?"));
            break;
        default:
            break;
        }
        painter->restore();
    }
};

class Frame : public Decoration
{
    Q_OBJECT

public:
    explicit Frame(QObject *parent = nullptr, const QVariantList &args = {})
        : Decoration(parent, args)
    {
    }

    bool init() override
    {
        const auto *w = window();
        m_left = new DecorationButtonGroup(DecorationButtonGroup::Position::Left, this, &Button::create);
        m_right = new DecorationButtonGroup(DecorationButtonGroup::Position::Right, this, &Button::create);
        connect(w, &DecoratedWindow::sizeChanged, this, &Frame::arrange);
        connect(w, &DecoratedWindow::maximizedChanged, this, &Frame::arrange);
        connect(w, &DecoratedWindow::captionChanged, this, &Frame::look);
        connect(w, &DecoratedWindow::activeChanged, this, &Frame::look);
        connect(w, &DecoratedWindow::paletteChanged, this, [this] {
            update();
        });
        connect(m_left, &DecorationButtonGroup::geometryChanged, this, &Frame::place);
        connect(m_right, &DecorationButtonGroup::geometryChanged, this, &Frame::place);
        connect(feed(), &AgentFeed::changed, this, &Frame::look);
        setOpaque(false);
        arrange();
        look();
        return true;
    }

    void paint(QPainter *painter, const QRectF &area) override
    {
        const auto *w = window();
        const bool whole = w->isMaximized();
        const auto group = w->isActive() ? ColorGroup::Active : ColorGroup::Inactive;
        const QRectF all(QPointF(0, 0), size());
        QPainterPath shape;
        if (whole) {
            shape.addRect(all);
        } else {
            shape.addPolygon(QPolygonF{all.topLeft(), {all.right() - Cut, 0}, {all.right(), Cut}, all.bottomRight(), all.bottomLeft()});
            shape.closeSubpath();
        }

        painter->save();
        painter->setRenderHint(QPainter::Antialiasing);
        painter->fillPath(shape, w->color(group, ColorRole::TitleBar));
        if (!whole) {
            const qreal width = m_agent.isEmpty() ? Line : Edge;
            painter->setClipPath(shape);
            // Half of the line falls outside of the shape and is clipped off.
            painter->strokePath(shape, QPen(m_agent.isEmpty() ? Grey : Red, width * 2, Qt::SolidLine, Qt::SquareCap, Qt::MiterJoin));
            painter->setClipping(false);
        } else if (!m_agent.isEmpty()) {
            painter->fillRect(QRectF(0, 0, all.width(), Edge), Red);
        }

        painter->setFont(settings()->font());
        const QFontMetricsF metrics(settings()->font());
        QRectF line(m_left->geometry().right() + 8, borderTop() - Title, 0, Title);
        line.setRight(m_right->geometry().left() - 8);
        QString note = m_agent.isEmpty() ? QString() : m_agent + QStringLiteral(" is in here");
        qreal noteWidth = note.isEmpty() ? 0 : metrics.horizontalAdvance(note) + 14;
        if (noteWidth > line.width() / 2) {
            note.clear(); // the red frame says enough on a narrow window
            noteWidth = 0;
        }
        const QString title = metrics.elidedText(w->caption(), Qt::ElideMiddle, line.width() - noteWidth);
        painter->setPen(w->color(group, ColorRole::Foreground));
        painter->drawText(line, Qt::AlignVCenter | Qt::AlignLeft | Qt::TextSingleLine, title);
        if (!note.isEmpty()) {
            painter->setPen(RedText);
            painter->drawText(line.adjusted(metrics.horizontalAdvance(title) + 14, 0, 0, 0), Qt::AlignVCenter | Qt::AlignLeft | Qt::TextSingleLine, note);
        }
        painter->restore();
        m_left->paint(painter, area);
        m_right->paint(painter, area);
    }

private:
    void arrange()
    {
        const auto *w = window();
        const qreal side = w->isMaximizedHorizontally() ? 0 : Edge;
        const qreal top = w->isMaximizedVertically() ? 0 : Edge;
        setBorders(QMarginsF(side, top + Title, side, w->isMaximizedVertically() ? 0 : Edge));
        setResizeOnlyBorders(w->isResizeable() && !w->isMaximized() ? QMarginsF(6, 6, 6, 6) : QMarginsF());
        setTitleBar(QRectF(0, 0, size().width(), borderTop()));
        place();
        update();
    }

    void place()
    {
        const qreal y = borderTop() - Title;
        m_left->setPos(QPointF(borderLeft() + 6, y));
        m_right->setPos(QPointF(size().width() - (window()->isMaximized() ? 4 : Cut) - m_right->geometry().width(), y));
    }

    void look()
    {
        m_agent = feed()->userOf(window()->caption(), window()->windowClass(), window()->isActive());
        update();
    }

    DecorationButtonGroup *m_left = nullptr;
    DecorationButtonGroup *m_right = nullptr;
    QString m_agent;
};

K_PLUGIN_FACTORY_WITH_JSON(FrameFactory, "org.zorvakos.shadow.json", registerPlugin<Frame>();)

#include "frame.moc"
