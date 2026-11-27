add_executable(pool_check pool_check.cpp)
target_link_libraries(pool_check PRIVATE wag_container)
set_target_properties(pool_check PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")

add_executable(motion_update motion_update.cpp)
target_link_libraries(motion_update PRIVATE wag_container)
set_target_properties(motion_update PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")

# Keep append-only engine logs separate from other tests and runs.
set(pool_check_run_dir "${CMAKE_CURRENT_BINARY_DIR}/pool_check_run")
file(MAKE_DIRECTORY "${pool_check_run_dir}")
add_custom_target(check_pool
    COMMAND "${CMAKE_COMMAND}" -E rm -f engine.log engine.full.log
    COMMAND $<TARGET_FILE:pool_check>
    COMMAND "${CMAKE_COMMAND}" "-DPOOL_CHECK=$<TARGET_FILE:pool_check>"
            -P "${CMAKE_CURRENT_SOURCE_DIR}/check_pool_failures.cmake"
    DEPENDS pool_check
    WORKING_DIRECTORY "${pool_check_run_dir}"
    USES_TERMINAL
    VERBATIM)

add_executable(hit_check hit_check.cpp)
target_link_libraries(hit_check PRIVATE wag_container wag_build_config)

add_executable(collide_check collide_check.cpp)
target_link_libraries(collide_check PRIVATE wag_container wag_build_config)

add_executable(bounds_partition_check bounds_partition_check.cpp)
target_link_libraries(bounds_partition_check PRIVATE wag_container wag_build_config)

add_executable(bounds_partition_bench bounds_partition_bench.cpp)
target_link_libraries(bounds_partition_bench PRIVATE wag_container wag_build_config)

add_executable(rng_contract ../tests/rng_contract.cpp)
target_link_libraries(rng_contract PRIVATE wag_rng wag_build_config)
set_target_properties(hit_check collide_check bounds_partition_check bounds_partition_bench rng_contract PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_CURRENT_BINARY_DIR}")
