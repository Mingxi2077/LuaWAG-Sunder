add_library(package_root_probe MODULE package_root_probe.cpp)
target_link_libraries(package_root_probe PRIVATE wag_sdl3 wag_luajit)
set_target_properties(package_root_probe PROPERTIES
    PREFIX ""
    LIBRARY_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}"
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")

add_executable(audio_pcm_reclaim audio_pcm_reclaim.cpp)
target_link_libraries(audio_pcm_reclaim PRIVATE wag_audio wag_build_config)
set_target_properties(audio_pcm_reclaim PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")

if(NOT WIN32 AND NOT CMAKE_SYSTEM_NAME STREQUAL "Linux")
    return()
endif()

get_target_property(test_engine_libs LuaWAG LINK_LIBRARIES)
add_executable(reload_preflight_gc reload_preflight_gc.cpp)
target_link_libraries(reload_preflight_gc PRIVATE ${test_engine_libs} wag_luajit)
set_target_properties(reload_preflight_gc PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")

if(WAG_DEVTOOLS_TRACE)
    add_executable(render_trace render_trace.cpp)
    target_link_libraries(render_trace PRIVATE wag_draw wag_devtools wag_build_config)
    set_target_properties(render_trace PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")
endif()

if(NOT WIN32)
    return()
endif()

add_library(focus_input_inject MODULE focus_input_inject.cpp)
target_link_libraries(focus_input_inject PRIVATE wag_sdl3 wag_luajit)
set_target_properties(focus_input_inject PROPERTIES
    PREFIX ""
    LIBRARY_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}"
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")

add_library(reload_window_inject MODULE reload_window_inject.cpp)
target_link_libraries(reload_window_inject PRIVATE wag_sdl3 wag_luajit comctl32)
set_target_properties(reload_window_inject PROPERTIES
    PREFIX ""
    LIBRARY_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}"
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")

add_library(input_batch_inject MODULE input_batch_inject.cpp)
# The existing Windows package-root workflow builds this target before running the fixture.
add_dependencies(input_batch_inject package_root_probe)
target_link_libraries(input_batch_inject PRIVATE wag_sdl3 wag_luajit)
set_target_properties(input_batch_inject PROPERTIES
    PREFIX ""
    LIBRARY_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}"
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")

add_executable(draw_contract draw_contract.cpp)
target_link_libraries(draw_contract PRIVATE ${test_engine_libs} wag_sdl3 opengl32)
set_target_properties(draw_contract PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")
