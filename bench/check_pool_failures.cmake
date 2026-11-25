function(check_pool_failure mode expected)
    execute_process(COMMAND "${POOL_CHECK}" "${mode}"
        RESULT_VARIABLE result
        ERROR_VARIABLE diagnostic
        ENCODING UTF-8)
    string(FIND "${diagnostic}" "${expected}" diagnostic_pos)
    if(result STREQUAL "0" OR diagnostic_pos EQUAL -1)
        message(FATAL_ERROR "pool_check ${mode} (${result}):\n${diagnostic}")
    endif()
    message(STATUS "pool_check ${mode}: ${expected} (${result})")
endfunction()

check_pool_failure(--expect-full "child 已满")
check_pool_failure(--expect-stale "代号不匹配（旧句柄）")
