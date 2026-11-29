function(expect_grid_rejection mode coverage)
    execute_process(COMMAND "${COLLIDE_CHECK}" "${mode}"
        TIMEOUT 2
        RESULT_VARIABLE result
        ERROR_VARIABLE diagnostic
        ENCODING UTF-8)
    set(expected "一个 AABB 覆盖了 ${coverage} 个格子（上限 4096）")
    string(FIND "${diagnostic}" "${expected}" position)
    if(result STREQUAL "0" OR result MATCHES "[Tt]imeout" OR position EQUAL -1)
        message(FATAL_ERROR "collide_check ${mode} (${result}):\n${diagnostic}")
    endif()
    message(STATUS "collide_check ${mode}: ${expected} (${result})")
endfunction()

expect_grid_rejection(--oversize-one-row "4097")
expect_grid_rejection(--oversize-both-axes "4000000001 × 4000000001")
