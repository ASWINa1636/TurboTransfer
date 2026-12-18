cmake_minimum_required(VERSION 3.20)
string(RANDOM LENGTH 20 nonce)
set(dir "${CMAKE_CURRENT_BINARY_DIR}/reliable-faults-${nonce}")
if(EXISTS "${dir}")
  message(FATAL_ERROR "Fixture collision")
endif()
file(MAKE_DIRECTORY "${dir}")
string(REPEAT "0123456789abcdef" 65536 payload)
file(WRITE "${dir}/src" "${payload}")
file(SHA256 "${dir}/src" expected)
get_filename_component(shim_dir "${SHIM}" DIRECTORY)
get_filename_component(shim_name "${SHIM}" NAME)

function(run_case mode label expected_rc)
  execute_process(COMMAND "${CMAKE_COMMAND}" -E env "LD_PRELOAD=./${shim_name}"
                  "TURBO_RELIABLE_WRITE=${mode}" ${PROGRAM} "${dir}/src" "${dir}/dst-${label}"
                  ${ARGN}
                  WORKING_DIRECTORY "${shim_dir}"
                  RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE err)
  set(RC "${rc}" PARENT_SCOPE)
  set(OUT "${out}" PARENT_SCOPE)
  set(ERR "${err}" PARENT_SCOPE)
  if(NOT rc EQUAL expected_rc)
    message(FATAL_ERROR "${label}: exit ${rc}, expected ${expected_rc}: ${err}")
  endif()
endfunction()

function(no_leftovers label)
  file(GLOB staging "${dir}/.turbotransfer-*")
  if(EXISTS "${dir}/dst-${label}" OR staging)
    message(FATAL_ERROR "${label}: destination or staging left behind")
  endif()
endfunction()

# Disk full and device errors must fail without publishing or leaving staging.
run_case(diskfull diskfull 1)
no_leftovers(diskfull)
run_case(device device 1)
no_leftovers(device)

# Short writes must be completed, not reported as success with missing bytes.
run_case(partial partial 0)
file(SHA256 "${dir}/dst-partial" actual)
if(NOT actual STREQUAL expected)
  message(FATAL_ERROR "partial: content mismatch")
endif()
file(REMOVE "${dir}/dst-partial")

# A transient write error is retried only when the caller asked for retries.
run_case(retry-once retry 0 --retries 1)
file(SHA256 "${dir}/dst-retry" actual)
if(NOT actual STREQUAL expected)
  message(FATAL_ERROR "retry: content mismatch")
endif()
file(REMOVE "${dir}/dst-retry")
run_case(retry-once no-retry 1)
no_leftovers(no-retry)

# An unwritable destination directory must fail without publishing. This needs a
# POSIX filesystem that honours modes, so use /tmp rather than the drvfs build
# directory, and skip the check when running as root.
execute_process(COMMAND id -u OUTPUT_VARIABLE uid OUTPUT_STRIP_TRAILING_WHITESPACE)
if(NOT uid STREQUAL "0")
  set(locked "/tmp/turbotransfer-locked-${nonce}")
  file(MAKE_DIRECTORY "${locked}")
  file(CHMOD "${locked}" PERMISSIONS OWNER_READ OWNER_EXECUTE)
  execute_process(COMMAND ${PROGRAM} "${dir}/src" "${locked}/dst"
                  RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE err)
  if(NOT rc EQUAL 1 OR EXISTS "${locked}/dst")
    message(FATAL_ERROR "access denied: exit ${rc}: ${err}")
  endif()
  file(CHMOD "${locked}" PERMISSIONS OWNER_READ OWNER_WRITE OWNER_EXECUTE)
  file(REMOVE_RECURSE "${locked}")
endif()

# An unsupported filesystem (procfs) must fail cleanly, never create files.
if(EXISTS "/proc/self")
  execute_process(COMMAND ${PROGRAM} "${dir}/src" "/proc/turbotransfer-${nonce}"
                  RESULT_VARIABLE rc OUTPUT_VARIABLE out ERROR_VARIABLE err)
  if(NOT rc EQUAL 1 OR EXISTS "/proc/turbotransfer-${nonce}")
    message(FATAL_ERROR "procfs: exit ${rc}: ${err}")
  endif()
endif()

file(REMOVE_RECURSE "${dir}")
