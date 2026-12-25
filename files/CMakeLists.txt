# The part of ZorvakOS Files that runs inside Dolphin; see plugin.cpp.
cmake_minimum_required(VERSION 3.25)
project(zorvakfiles LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_VISIBILITY_PRESET hidden)
set(CMAKE_AUTOMOC ON)

find_package(Qt6 6.8 REQUIRED COMPONENTS Core Gui Widgets Network)
find_package(KF6KIO REQUIRED)
find_package(KF6I18n REQUIRED)
find_package(KF6XmlGui REQUIRED)

add_library(zorvakfiles MODULE plugin.cpp channel.cpp window.cpp changes.cpp dialogs.cpp)
set_target_properties(zorvakfiles PROPERTIES PREFIX "")
target_compile_definitions(zorvakfiles PRIVATE QT_NO_CAST_FROM_BYTEARRAY QT_NO_KEYWORDS)
target_compile_options(zorvakfiles PRIVATE -Wall -Wextra -Werror)
target_link_libraries(zorvakfiles PRIVATE
    Qt6::Core Qt6::Gui Qt6::Widgets Qt6::Network KF6::KIOCore KF6::KIOWidgets KF6::I18n KF6::XmlGui)

execute_process(COMMAND qtpaths6 --query QT_INSTALL_PLUGINS OUTPUT_VARIABLE QT_PLUGINS OUTPUT_STRIP_TRAILING_WHITESPACE)
install(TARGETS zorvakfiles LIBRARY DESTINATION "${QT_PLUGINS}/generic")
