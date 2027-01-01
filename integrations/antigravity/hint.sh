#!/bin/sh
# Cheap prefilter. The Python handler checks the parsed JSON before acting.
# Never interpolate the event into a command or put user input in argv.
set +x
export LC_ALL=C
payload=$(/usr/bin/head -c 1048577)
case "$payload" in
    *SessionStart*) ;;
    *)
        # Skip leading workspace metadata, which may itself mention PointDesk.
        rest=${payload#*'"lastUserInput"'}
        if ! printf '%s' "$rest" | /usr/bin/grep -Eiq 'voice_instructions|screen|point|look|see|scrib|circ|drew|happ'; then
            printf '{}\n'
            exit 0
        fi
        ;;
esac
printf '%s' "$payload" | /usr/bin/python3 -I -B -S "${0%/*}/pointdesk_hint.py"
