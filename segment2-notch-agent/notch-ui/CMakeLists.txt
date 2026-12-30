cmake_minimum_required(VERSION 3.21)
project(woolly-notch-ui VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)

find_package(Qt6 REQUIRED COMPONENTS Core Gui Widgets Quick Network DBus)
find_package(KF6WindowSystem QUIET)

qt_standard_project_setup()

add_executable(woolly-notch-ui
    src/main.cpp
    src/ws_client.h
    src/ws_client.cpp
    src/window_adapter.h
    src/window_adapter.cpp
    src/dbus_adaptor.h
    src/dbus_adaptor.cpp
    src/notch_controller.h
    src/notch_controller.cpp
)

qt_add_qml_module(woolly-notch-ui
    URI WoollyNotch
    VERSION 1.0
    QML_FILES
        src/qml/Main.qml
        src/qml/adapters/WaylandLayerShellAdapter.qml
        src/qml/adapters/FallbackWindowAdapter.qml
        src/qml/components/LogoBadge.qml
        src/qml/components/GelBubbles.qml
        src/qml/components/WaveformBars.qml
        src/qml/components/WorkingDots.qml
        src/qml/components/ConfirmCard.qml
        src/qml/components/ResponseCard.qml
        src/qml/components/ErrorCard.qml
)

target_link_libraries(woolly-notch-ui PRIVATE
    Qt6::Core
    Qt6::Gui
    Qt6::Widgets
    Qt6::Quick
    Qt6::Network
    Qt6::DBus
)

if(KF6WindowSystem_FOUND)
    target_link_libraries(woolly-notch-ui PRIVATE KF6::WindowSystem)
    target_compile_definitions(woolly-notch-ui PRIVATE WOOLLY_HAS_KWINDOWSYSTEM=1)
endif()
