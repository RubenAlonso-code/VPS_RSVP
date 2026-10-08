#!/bin/sh
#
# One-shot Garage bootstrap for the local stack.
#
# Creates, in order: the single-node cluster layout, the application bucket, and the application key
# with read/write/owner access on that bucket. The key is imported from the credentials in .env so
# that the application and the storage service agree on them, instead of Garage inventing a key that
# the application would never learn about.
#
# Idempotent: every step checks before acting. Re-running is safe.
#
# Exits non-zero on any failure, so that `depends_on: service_completed_successfully` genuinely gates
# the API and the worker.

set -eu

# By default the admin CLI talks to the node through the config file (rpc_public_addr 127.0.0.1),
# which works because this job shares the server's network namespace and mounts its metadata
# directory read-only. GARAGE_RPC_HOST exists only as an override for a remote cluster, in which case
# it must be the full form <full-node-id>@<host>:<port>.
RPC_HOST="${GARAGE_RPC_HOST:-}"
CONFIG="${GARAGE_CONFIG_FILE:-/etc/garage.toml}"

BUCKET="${OBJECT_STORAGE_BUCKET:?OBJECT_STORAGE_BUCKET is required}"
ACCESS_KEY="${OBJECT_STORAGE_ACCESS_KEY:?OBJECT_STORAGE_ACCESS_KEY is required}"
SECRET_KEY="${OBJECT_STORAGE_SECRET_KEY:?OBJECT_STORAGE_SECRET_KEY is required}"
ZONE="${GARAGE_ZONE:-dc1}"
CAPACITY="${GARAGE_CAPACITY:-10G}"
KEY_NAME="${GARAGE_KEY_NAME:-rsvp-app}"
WAIT_ATTEMPTS="${GARAGE_WAIT_ATTEMPTS:-60}"

g() {
  if [ -n "$RPC_HOST" ]; then
    garage --config "$CONFIG" --rpc-host "$RPC_HOST" "$@"
  else
    garage --config "$CONFIG" "$@"
  fi
}

die() {
  echo "garage-init: ERROR: $*" >&2
  exit 1
}

echo "garage-init: waiting for the Garage node ..."
attempt=0
until g status >/dev/null 2>&1; do
  attempt=$((attempt + 1))
  [ "$attempt" -lt "$WAIT_ATTEMPTS" ] || die "node unreachable after $WAIT_ATTEMPTS attempts"
  sleep 2
done
echo "garage-init: node reachable"

NODE_ID="$(g status 2>/dev/null | awk 'length($1) >= 16 && $1 ~ /^[0-9a-f]+$/ { print $1; exit }')"
[ -n "$NODE_ID" ] || die "could not determine the node id from 'garage status'"
echo "garage-init: node id $NODE_ID"

# --- cluster layout -----------------------------------------------------------------------------
# A node without a role is reported by `layout show` as having no role, so its absence from the
# current layout is the condition to initialise.
if g layout show 2>/dev/null | grep -q "$NODE_ID"; then
  echo "garage-init: node already has a role; leaving the layout alone"
else
  g layout assign --zone "$ZONE" --capacity "$CAPACITY" "$NODE_ID" \
    || die "could not assign a role to $NODE_ID"
  g layout apply --version 1 || die "could not apply layout version 1"
  echo "garage-init: layout applied (zone=$ZONE capacity=$CAPACITY)"
fi

# --- bucket -------------------------------------------------------------------------------------
bucket_exists() {
  g bucket list 2>/dev/null | awk '{ print $1 }' | grep -qx "$BUCKET"
}

if bucket_exists; then
  echo "garage-init: bucket '$BUCKET' already exists"
else
  g bucket create "$BUCKET" || die "could not create bucket '$BUCKET'"
  echo "garage-init: bucket '$BUCKET' created"
fi

# --- application key ----------------------------------------------------------------------------
key_exists() {
  g key list 2>/dev/null | awk '{ print $1 }' | grep -qx "$ACCESS_KEY"
}

if key_exists; then
  echo "garage-init: key '$ACCESS_KEY' already exists"
else
  g key import "$ACCESS_KEY" "$SECRET_KEY" --yes -n "$KEY_NAME" \
    || die "could not import key '$ACCESS_KEY'"
  echo "garage-init: key '$ACCESS_KEY' imported as '$KEY_NAME'"
fi

g bucket allow --read --write --owner "$BUCKET" --key "$ACCESS_KEY" \
  || die "could not grant access to '$ACCESS_KEY' on '$BUCKET'"

# --- verification -------------------------------------------------------------------------------
g bucket info "$BUCKET" || die "bucket '$BUCKET' is not readable after setup"

echo "garage-init: storage ready — bucket '$BUCKET', key '$ACCESS_KEY'"
