# Sourced by tests/run-e2e.sh: the observations of the runner, each checked. A
# claim of a phase rests on a container that was found, a log that was read and a
# file that was written; where one of them is missing the function fails and says so.

# container <service>: the id of the one container of the service, 64 hex digits
container() {
    local ids
    if ! ids=$("${COMPOSE[@]}" ps -q "$1"); then
        echo "the containers of the service $1 could not be listed" >&2
        return 1
    fi
    if [[ ! "${ids}" =~ ^[0-9a-f]{64}$ ]]; then
        echo "the service $1 has no single container with a valid id: '${ids}'" >&2
        return 1
    fi
    printf '%s\n' "${ids}"
}

# collect_log <file> <compose logs argument>...: appends the logs of services to a file; a log
# that cannot be read fails
collect_log() {
    local file="$1"
    shift
    if ! "${COMPOSE[@]}" logs --no-color "$@" >> "${file}" 2>&1; then
        echo "FAIL  log_read: the logs ${*} could not be read into ${file}" >&2
        return 1
    fi
}

# require_artifact <name> <file>: the file exists and holds something
require_artifact() {
    if [[ ! -s "$2" ]]; then
        echo "  FAIL  $1: $2 is missing or empty"
        return 1
    fi
}
