#include "agentfeed.h"

#include <QQmlEngine>
#include <QQmlExtensionPlugin>

class AgentsPlugin : public QQmlExtensionPlugin
{
    Q_OBJECT
    Q_PLUGIN_METADATA(IID QQmlExtensionInterface_iid)

public:
    void registerTypes(const char *uri) override
    {
        qmlRegisterType<AgentFeed>(uri, 1, 0, "AgentFeed");
    }
};

#include "plugin.moc"
