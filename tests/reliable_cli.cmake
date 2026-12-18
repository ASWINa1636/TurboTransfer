cmake_minimum_required(VERSION 3.20)
string(RANDOM LENGTH 20 nonce)
set(dir "${CMAKE_CURRENT_BINARY_DIR}/reliable-${nonce}")
if(EXISTS "${dir}")
  message(FATAL_ERROR "Fixture collision")
endif()
file(MAKE_DIRECTORY "${dir}/src/tree/nested" "${dir}/dst")

file(WRITE "${dir}/src/single.bin" "single-file-payload")
file(WRITE "${dir}/src/tree/one.txt" "one")
file(WRITE "${dir}/src/tree/nested/two.bin" "two-two-two")

function(run_ok label)
  execute_process(COMMAND ${PROGRAM} ${ARGN}
                  RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE err)
  if(NOT rc EQUAL 0)
    message(FATAL_ERROR "${label} failed (${rc}): ${err}")
  endif()
  set(RESULT "${out}" PARENT_SCOPE)
endfunction()

# Verified single-file copy.
run_ok("single verify" "${dir}/src/single.bin" "${dir}/dst/single.bin" --verify)
string(JSON files GET "${RESULT}" files_copied)
string(JSON verified GET "${RESULT}" files_verified)
string(JSON errors GET "${RESULT}" error_count)
if(NOT files EQUAL 1 OR NOT verified EQUAL 1 OR NOT errors EQUAL 0)
  message(FATAL_ERROR "Single verified copy reported ${RESULT}")
endif()
file(SHA256 "${dir}/src/single.bin" expected)
file(SHA256 "${dir}/dst/single.bin" actual)
if(NOT expected STREQUAL actual)
  message(FATAL_ERROR "Single copy content mismatch")
endif()

# Unverified copy reports zero verified files but still succeeds.
run_ok("single plain" "${dir}/src/single.bin" "${dir}/dst/plain.bin")
string(JSON verified GET "${RESULT}" files_verified)
if(NOT verified EQUAL 0)
  message(FATAL_ERROR "Unverified copy claimed verification: ${RESULT}")
endif()

# A verified tree copy reports every file.
run_ok("tree verify" "${dir}/src/tree" "${dir}/dst/tree" --verify)
string(JSON files GET "${RESULT}" files_copied)
string(JSON verified GET "${RESULT}" files_verified)
string(JSON dirs GET "${RESULT}" directories_created)
if(NOT files EQUAL 2 OR NOT verified EQUAL 2 OR NOT dirs EQUAL 2)
  message(FATAL_ERROR "Tree verified copy reported ${RESULT}")
endif()
file(SHA256 "${dir}/src/tree/nested/two.bin" expected)
file(SHA256 "${dir}/dst/tree/nested/two.bin" actual)
if(NOT expected STREQUAL actual)
  message(FATAL_ERROR "Nested tree content mismatch")
endif()

# An existing destination is refused and never modified.
file(WRITE "${dir}/dst/keep.bin" "keep-me")
execute_process(COMMAND ${PROGRAM} "${dir}/src/single.bin" "${dir}/dst/keep.bin" --verify
                RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE err)
if(NOT rc EQUAL 1)
  message(FATAL_ERROR "Existing destination was not refused: ${rc} ${err}")
endif()
file(READ "${dir}/dst/keep.bin" kept)
if(NOT kept STREQUAL "keep-me")
  message(FATAL_ERROR "Existing destination was modified")
endif()

# Strategy selection drives real execution and reports what ran.
run_ok("single strategy" "${dir}/src/single.bin" "${dir}/dst/strategy.bin"
       --strategy buffered --chunk-kib 64 --verify)
string(JSON requested GET "${RESULT}" strategy_requested)
string(JSON used GET "${RESULT}" strategy_used)
string(JSON fallbacks GET "${RESULT}" strategy_fallbacks)
if(NOT requested STREQUAL "buffered" OR NOT used STREQUAL "buffered" OR NOT fallbacks EQUAL 0)
  message(FATAL_ERROR "Buffered strategy was not executed: ${RESULT}")
endif()
file(SHA256 "${dir}/src/single.bin" expected)
file(SHA256 "${dir}/dst/strategy.bin" actual)
if(NOT expected STREQUAL actual)
  message(FATAL_ERROR "Strategy copy content mismatch")
endif()

# A strategy the destination cannot honour falls back only when allowed, and
# the fallback is reported instead of silently claiming the requested mode.
run_ok("tree fallback" "${dir}/src/tree" "${dir}/dst/tree-fallback"
       --strategy direct --allow-fallback --verify)
string(JSON used GET "${RESULT}" strategy_used)
string(JSON fallbacks GET "${RESULT}" strategy_fallbacks)
string(JSON verified GET "${RESULT}" files_verified)
if(NOT used STREQUAL "buffered" OR NOT fallbacks GREATER 0 OR NOT verified EQUAL 2)
  message(FATAL_ERROR "Direct fallback was not reported: ${RESULT}")
endif()

# Without permission, an unavailable strategy is an error, not a silent mode
# change, and nothing is published.
execute_process(COMMAND ${PROGRAM} "${dir}/src/single.bin" "${dir}/dst/no-fallback.bin"
                        --strategy direct
                RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE err)
if(NOT rc EQUAL 1 OR NOT err MATCHES "unavailable")
  message(FATAL_ERROR "Unexpected fallback was not refused: ${rc} ${err}")
endif()
if(EXISTS "${dir}/dst/no-fallback.bin")
  message(FATAL_ERROR "Refused fallback still published a destination")
endif()

# An unknown strategy is rejected before any data moves.
execute_process(COMMAND ${PROGRAM} "${dir}/src/single.bin" "${dir}/dst/unknown.bin"
                        --strategy warp
                RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE err)
if(NOT rc EQUAL 1 OR NOT err MATCHES "unknown strategy")
  message(FATAL_ERROR "Unknown strategy was not rejected: ${rc} ${err}")
endif()

# Usage errors are distinct from transfer failures.
execute_process(COMMAND ${PROGRAM} "${dir}/src/single.bin"
                RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE err)
if(NOT rc EQUAL 2 OR NOT err MATCHES "Usage")
  message(FATAL_ERROR "Missing argument was not a usage error: ${rc} ${err}")
endif()
execute_process(COMMAND ${PROGRAM} "${dir}/src/single.bin" "${dir}/dst/a" "${dir}/dst/b"
                RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE err)
if(NOT rc EQUAL 2)
  message(FATAL_ERROR "Excess argument was not a usage error: ${rc} ${err}")
endif()

# A missing source fails without creating anything.
execute_process(COMMAND ${PROGRAM} "${dir}/src/absent.bin" "${dir}/dst/absent.bin"
                RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE err)
if(NOT rc EQUAL 1)
  message(FATAL_ERROR "Missing source did not fail: ${rc}")
endif()
if(EXISTS "${dir}/dst/absent.bin")
  message(FATAL_ERROR "Missing source created a destination")
endif()

file(REMOVE_RECURSE "${dir}")
