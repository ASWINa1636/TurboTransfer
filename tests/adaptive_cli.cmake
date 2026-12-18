cmake_minimum_required(VERSION 3.20)
string(RANDOM LENGTH 20 nonce)
set(dir "${CMAKE_CURRENT_BINARY_DIR}/adaptive-${nonce}")
if(EXISTS "${dir}")
  message(FATAL_ERROR "Fixture collision")
endif()
file(MAKE_DIRECTORY "${dir}/src" "${dir}/dst")
file(WRITE "${dir}/src/payload" "payload")
set(store "${dir}/profiles.v1")

function(run_ok label)
  execute_process(COMMAND ${PROGRAM} ${ARGN}
                  RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE err)
  if(NOT rc EQUAL 0)
    message(FATAL_ERROR "${label} failed (${rc}): ${err}")
  endif()
  set(RESULT "${out}" PARENT_SCOPE)
endfunction()

run_ok("detect" detect "${dir}/src" "${dir}/dst")
string(JSON schema GET "${RESULT}" schema)
string(JSON filesystem GET "${RESULT}" capabilities destination filesystem)
string(JSON same_volume GET "${RESULT}" capabilities same_volume)
string(JSON device_class GET "${RESULT}" capabilities destination device_class)
string(JSON bus GET "${RESULT}" capabilities destination bus)
string(JSON kind GET "${RESULT}" capabilities destination kind)
string(JSON removable TYPE "${RESULT}" capabilities destination removable)
string(JSON removable_known TYPE "${RESULT}" capabilities destination removable_known)
string(JSON rotational TYPE "${RESULT}" capabilities destination rotational)
string(JSON rotational_known TYPE "${RESULT}" capabilities destination rotational_known)
if(NOT schema EQUAL 1 OR filesystem STREQUAL "" OR same_volume STREQUAL "" OR
   device_class STREQUAL "" OR bus STREQUAL "" OR kind STREQUAL "" OR
   NOT removable STREQUAL "BOOLEAN" OR NOT removable_known STREQUAL "BOOLEAN" OR
   NOT rotational STREQUAL "BOOLEAN" OR NOT rotational_known STREQUAL "BOOLEAN")
  message(FATAL_ERROR "Incomplete capability output: ${RESULT}")
endif()

# No profile yet: buffered must be the conservative default.
run_ok("plan missing profile" plan "${dir}/src" "${dir}/dst" --store "${store}")
string(JSON strategy GET "${RESULT}" selection strategy)
string(JSON status GET "${RESULT}" profile status)
if(NOT strategy STREQUAL "buffered")
  message(FATAL_ERROR "Expected buffered without a profile, got ${strategy}")
endif()
if(NOT status STREQUAL "missing")
  message(FATAL_ERROR "Expected a missing profile, got ${status}")
endif()

# Explicitly disabling lookup must be reported, not invented.
run_ok("plan no profile" plan "${dir}/src" "${dir}/dst" --no-profile)
string(JSON status GET "${RESULT}" profile status)
if(NOT status STREQUAL "not-requested")
  message(FATAL_ERROR "Expected not-requested, got ${status}")
endif()

# A buffered override is always valid, including for a misaligned file size.
run_ok("buffered override" plan "${dir}/src" "${dir}/dst" --no-profile
       --override buffered --file-size 1000)
string(JSON strategy GET "${RESULT}" selection strategy)
if(NOT strategy STREQUAL "buffered")
  message(FATAL_ERROR "Buffered override was not honored")
endif()

# Invalid overrides are rejected with a nonzero exit code and a reason.
execute_process(COMMAND ${PROGRAM} plan "${dir}/src" "${dir}/dst" --no-profile
                        --override warp
                RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE err)
if(NOT rc EQUAL 3 OR NOT err MATCHES "unknown strategy")
  message(FATAL_ERROR "Invalid override was not rejected: ${rc} ${err}")
endif()

# Persist caller-supplied evidence, then confirm it round-trips.
run_ok("record buffered" profile record "${dir}/dst" --store "${store}"
       --strategy buffered --mib-s 100 --bytes 134217728 --runs 3
       --checksum --flush --report test-fixture)

run_ok("profile show" profile show --store "${store}")
string(JSON count LENGTH "${RESULT}" profiles)
if(NOT count EQUAL 1)
  message(FATAL_ERROR "Expected one stored profile, got ${count}")
endif()

run_ok("plan matched" plan "${dir}/src" "${dir}/dst" --store "${store}")
string(JSON status GET "${RESULT}" profile status)
string(JSON strategy GET "${RESULT}" selection strategy)
if(NOT status STREQUAL "matched" OR NOT strategy STREQUAL "buffered")
  message(FATAL_ERROR "Stored profile was not matched: ${status} ${strategy}")
endif()

run_ok("unmeasured CPU" profile show --store "${store}")
string(JSON metric_type TYPE "${RESULT}" profiles 0 records 0 cpu_seconds)
if(NOT metric_type STREQUAL "NULL")
  message(FATAL_ERROR "An unreported CPU measurement must be null")
endif()

# A validated direct record wins only when the capability gate allows it.
run_ok("record direct" profile record "${dir}/dst" --store "${store}"
       --strategy direct --mib-s 400 --bytes 134217728 --runs 3
       --checksum --flush --report test-fixture)
run_ok("plan validated" plan "${dir}/src" "${dir}/dst" --store "${store}")
string(JSON direct_io GET "${RESULT}" capabilities destination direct_io)
string(JSON strategy GET "${RESULT}" selection strategy)
if(direct_io AND NOT strategy STREQUAL "direct")
  message(FATAL_ERROR "Validated direct record was not selected: ${strategy}")
elseif(NOT direct_io AND NOT strategy STREQUAL "buffered")
  message(FATAL_ERROR "Direct selected without capability support: ${strategy}")
endif()

# A record update must replace the same strategy instead of duplicating it.
run_ok("record update" profile record "${dir}/dst" --store "${store}"
       --strategy buffered --mib-s 120 --bytes 134217728 --runs 3
       --checksum --flush --report test-fixture)
run_ok("profile show updated" profile show --store "${store}")
string(JSON records LENGTH "${RESULT}" profiles 0 records)
if(NOT records EQUAL 2)
  message(FATAL_ERROR "Expected two records after update, got ${records}")
endif()

run_ok("record scoped" profile record "${dir}/dst" --source "${dir}/src" --store "${store}"
       --strategy buffered --mib-s 100 --bytes 134217728 --runs 3 --chunk-kib 1024
       --cpu-seconds 0.25 --peak-memory-mib 8 --checksum --flush --report fixture)
string(JSON chunk GET "${RESULT}" profile records 0 chunk_kib)
string(JSON category GET "${RESULT}" profile records 0 file_category)
if(NOT chunk EQUAL 1024 OR NOT category STREQUAL "medium")
  message(FATAL_ERROR "Combination evidence did not round trip")
endif()
run_ok("reload scoped" profile show --store "${store}")
string(JSON count LENGTH "${RESULT}" profiles)
if(NOT count EQUAL 2)
  message(FATAL_ERROR "Recording a combination replaced the legacy profile")
endif()

# Invalid record input is refused before anything is persisted.
execute_process(COMMAND ${PROGRAM} profile record "${dir}/dst" --store "${store}"
                        --strategy buffered --mib-s 100 --bytes 1 --runs 0
                RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE err)
if(NOT rc EQUAL 2 OR NOT err MATCHES "runs")
  message(FATAL_ERROR "Invalid run count was not refused: ${rc} ${err}")
endif()
execute_process(COMMAND ${PROGRAM} profile record "${dir}/dst" --store "${store}"
                        --strategy warp --mib-s 100 --bytes 1 --runs 3
                RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE err)
if(NOT rc EQUAL 2 OR NOT err MATCHES "Unknown strategy")
  message(FATAL_ERROR "Invalid record strategy was not refused: ${rc} ${err}")
endif()
execute_process(COMMAND ${PROGRAM} profile record "${dir}/dst" --store "${store}"
                        --strategy buffered --mib-s 0 --bytes 1 --runs 3
                RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE err)
if(NOT rc EQUAL 2 OR NOT err MATCHES "positive")
  message(FATAL_ERROR "Zero throughput was not refused: ${rc} ${err}")
endif()

# A differently versioned store is stale, never trusted.
file(WRITE "${store}" "turbo-profile-version=99\n[profile]\nfingerprint=deadbeef\n")
run_ok("plan stale version" plan "${dir}/src" "${dir}/dst" --store "${store}")
string(JSON status GET "${RESULT}" profile status)
string(JSON strategy GET "${RESULT}" selection strategy)
if(NOT status STREQUAL "stale" OR NOT strategy STREQUAL "buffered")
  message(FATAL_ERROR "Stale version was not rejected: ${status} ${strategy}")
endif()

# Oversized stores are rejected by the bounded reader.
string(REPEAT "0123456789abcdef" 70000 oversized)
file(WRITE "${store}" "turbo-profile-version=1\n${oversized}")
run_ok("plan oversized" plan "${dir}/src" "${dir}/dst" --store "${store}")
string(JSON status GET "${RESULT}" profile status)
if(NOT status STREQUAL "stale")
  message(FATAL_ERROR "Oversized store was not rejected: ${status}")
endif()

file(REMOVE_RECURSE "${dir}")
