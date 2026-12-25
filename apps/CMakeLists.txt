cmake_minimum_required(VERSION 3.22)
project(zorvak-apps LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
find_package(Qt6 6.8 REQUIRED COMPONENTS Quick Network)
qt_standard_project_setup(REQUIRES 6.8)

# One program for all of them; the name it is started by says which.
qt_add_executable(zorvak-settings main.cpp)
qt_add_qml_module(zorvak-settings
    URI Zorvak
    QML_FILES
        qml/AgentCard.qml qml/AgentHome.qml qml/Agents.qml qml/AppRow.qml qml/Automations.qml qml/Choose.qml
        qml/CutBox.qml qml/Entry.qml qml/Level.qml qml/Line.qml qml/Memory.qml qml/ModelRow.qml qml/Note.qml
        qml/OwnServer.qml qml/Permissions.qml qml/Phones.qml qml/Press.qml qml/Settings.qml qml/SettingRow.qml
        qml/SideItem.qml qml/SkillFacts.qml qml/SkillRow.qml qml/Skills.qml qml/Store.qml qml/Teach.qml
        qml/Timeline.qml qml/TimelineBack.qml qml/TimelineStep.qml qml/Toggle.qml qml/Wifi.qml
    SOURCES agentd.h helper.h
)
target_compile_options(zorvak-settings PRIVATE -Wall -Wextra -Werror)
target_link_libraries(zorvak-settings PRIVATE Qt6::Quick Qt6::Network)

install(TARGETS zorvak-settings DESTINATION bin)
# Hard links: with symbolic ones, the bar took the window of every one of them for Settings.
foreach(name zorvak-store zorvak-skills zorvak-timeline zorvak-agent-home)
    install(CODE "file(CREATE_LINK \"\$ENV{DESTDIR}${CMAKE_INSTALL_PREFIX}/bin/zorvak-settings\" \"\$ENV{DESTDIR}${CMAKE_INSTALL_PREFIX}/bin/${name}\")")
endforeach()
