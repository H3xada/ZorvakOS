// Runs agentd.agent_home, the part of the agent home screen that works with the
// person's own files and programs, and hands its lines of JSON to the page.
#pragma once

#include <QJsonDocument>
#include <QJsonObject>
#include <QObject>
#include <QProcess>
#include <QtQml/qqmlregistration.h>

class Helper : public QObject
{
    Q_OBJECT
    QML_ELEMENT
    Q_PROPERTY(bool running READ running NOTIFY runningChanged)

public:
    explicit Helper(QObject *parent = nullptr)
        : QObject(parent)
    {
        connect(&m_process, &QProcess::stateChanged, this, &Helper::runningChanged);
        connect(&m_process, &QProcess::readyReadStandardOutput, this, [this] {
            while (m_process.canReadLine()) {
                const QJsonObject said = QJsonDocument::fromJson(m_process.readLine()).object();
                if (said.contains(QStringLiteral("error")))
                    m_error = said.value(QStringLiteral("error")).toString();
                else if (!said.isEmpty())
                    Q_EMIT line(said.toVariantMap());
            }
        });
        connect(&m_process, &QProcess::finished, this, [this](int code, QProcess::ExitStatus status) {
            if (m_error.isEmpty() && (code != 0 || status != QProcess::NormalExit) && !m_cancelled)
                m_error = tr("A part of ZorvakOS did not work: %1").arg(QString::fromUtf8(m_process.readAllStandardError()).trimmed().right(300));
            Q_EMIT ended(m_error);
        });
        connect(&m_process, &QProcess::errorOccurred, this, [this](QProcess::ProcessError error) {
            if (error == QProcess::FailedToStart)
                Q_EMIT ended(tr("A part of ZorvakOS is missing: %1").arg(m_process.program()));
        });
    }

    ~Helper() override
    {
        cancel();
        m_process.waitForFinished(1000);
    }

    bool running() const { return m_process.state() != QProcess::NotRunning; }

    Q_INVOKABLE void run(const QStringList &arguments)
    {
        if (running())
            return;
        m_error.clear();
        m_cancelled = false;
        m_process.start(qEnvironmentVariable("ZORVAK_PYTHON", QStringLiteral("/usr/libexec/agentd/bin/python3")),
                        QStringList{QStringLiteral("-m"), QStringLiteral("agentd.agent_home")} + arguments);
    }

    Q_INVOKABLE void tell(const QString &text) { m_process.write(text.toUtf8() + '\n'); }

    Q_INVOKABLE void cancel()
    {
        m_cancelled = true;
        m_process.terminate();
    }

Q_SIGNALS:
    void line(const QVariantMap &said);
    void ended(const QString &error); // empty when it went well
    void runningChanged();

private:
    QProcess m_process;
    QString m_error;
    bool m_cancelled = false;
};
