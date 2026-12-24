# The compiled parts of the ZorvakOS desktop: the window frames, and what lets
# the panel see and stop agents. Everything else is QML under system_files.
cmake_minimum_required(VERSION 3.22)
project(zorvak-desktop CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)
set(BUILD_SHARED_LIBS ON) # otherwise KDE makes its plugins static
if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release)
endif()
add_compile_options(-Wall -Wextra)

find_package(ECM REQUIRED NO_MODULE)
list(APPEND CMAKE_MODULE_PATH ${ECM_MODULE_PATH})
find_package(Qt6 REQUIRED COMPONENTS Gui Network Qml)
include(KDEInstallDirs6) # asks Qt where its folders are
set(CMAKE_LIBRARY_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/bin)
find_package(KF6CoreAddons REQUIRED)
find_package(KDecoration3 REQUIRED)

add_library(zorvak-agentfeed STATIC feed/agentfeed.cpp)
set_target_properties(zorvak-agentfeed PROPERTIES POSITION_INDEPENDENT_CODE ON)
target_include_directories(zorvak-agentfeed PUBLIC feed)
target_link_libraries(zorvak-agentfeed PUBLIC Qt6::Core Qt6::Network)

kcoreaddons_add_plugin(org.zorvakos.shadow SOURCES frame/frame.cpp INSTALL_NAMESPACE org.kde.kdecoration3)
target_link_libraries(org.zorvakos.shadow PRIVATE zorvak-agentfeed KDecoration3::KDecoration KF6::CoreAddons Qt6::Gui)

add_library(zorvakagentsplugin MODULE feed/plugin.cpp)
target_link_libraries(zorvakagentsplugin PRIVATE zorvak-agentfeed Qt6::Qml)
install(TARGETS zorvakagentsplugin DESTINATION ${KDE_INSTALL_QMLDIR}/org/zorvakos/agents)
install(FILES feed/qmldir DESTINATION ${KDE_INSTALL_QMLDIR}/org/zorvakos/agents)
install(DIRECTORY ui/ DESTINATION ${KDE_INSTALL_QMLDIR}/org/zorvakos/ui)
