#!/bin/sh
set -e
cd "$(dirname "$0")"

echo "Starting Outbound Mass Caller..."

echo "Configuration:"
echo "   LiveKit: ${LIVEKIT_URL}"
echo "   Gemini: ${GEMINI_MODEL:-gemini-3.1-flash-live-preview}"
echo "   Supabase: ${SUPABASE_URL}"

echo "Starting FastAPI server on port 8000..."
uvicorn server:app --host 0.0.0.0 --port 8000 &
SERVER_PID=$!
trap 'kill $SERVER_PID 2>/dev/null || true' EXIT

sleep 2
if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    echo "FastAPI server failed to start."
    exit 1
fi

echo "Starting LiveKit agent worker..."
python agent.py start
