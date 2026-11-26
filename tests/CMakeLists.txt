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

add_executable(audio_pcm_reclaim audio_pcm_reclaim.cpp)
target_link_libraries(audio_pcm_reclaim PRIVATE wag_audio wag_build_config)
set_target_properties(audio_pcm_reclaim PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")

add_library(input_batch_inject MODULE input_batch_inject.cpp)
target_link_libraries(input_batch_inject PRIVATE wag_sdl3 wag_luajit)
set_target_properties(input_batch_inject PROPERTIES
    PREFIX ""
    LIBRARY_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}"
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")

add_executable(draw_contract draw_contract.cpp)
get_target_property(draw_contract_engine_libs LuaWAG LINK_LIBRARIES)
target_link_libraries(draw_contract PRIVATE ${draw_contract_engine_libs} wag_sdl3 opengl32)
set_target_properties(draw_contract PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")

add_executable(reload_preflight_gc reload_preflight_gc.cpp)
target_link_libraries(reload_preflight_gc PRIVATE ${draw_contract_engine_libs} wag_luajit)
set_target_properties(reload_preflight_gc PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")
