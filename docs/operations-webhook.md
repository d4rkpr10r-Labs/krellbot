# Check status and freeze entries away from the workstation

Run `krellbot operations-webhook --port 9985` on the workstation with an
existing Krellbot home. Stop it with Ctrl+C. Nothing starts automatically.

Set **KRELLBOT_STATUS_WEBHOOK_KEY** in this process's environment using a
secret manager. Generate 32 random bytes and encode as 64 hex digits.
For freeze access, set **KRELLBOT_FREEZE_WEBHOOK_KEY** to a different
independent key. With just the status key this listener is read-only.
Keep keys unique per home. Never use the outbound notification URLs or
exchange credentials for these keys.

The service listens on 127.0.0.1 alone. For remote operation, use an
authenticated private tunnel to that same port. Forward only this listener.
Keep the workstation port private. Block public ingress and disable header
and body logging. Restart with new keys to rotate access.

## Signed requests

Send empty POST requests with Content-Length 0, no cookies, Origin, query,
or transfer encoding. Preserve Host 127.0.0.1:9985 when using that port.
Sign the ASCII lines shown below with HMAC-SHA256, without a final newline.
Times are Unix seconds within 30 seconds of the workstation. Each path
accepts up to 30 authenticated requests per minute.

This example reads over the tunnel using environment values from the secret
manager. It prints only the bounded status response.

```python
import hmac, json, os, time
from http.client import HTTPConnection

def post(path, action, tag="-"):
    key = bytes.fromhex(os.environ[f"KRELLBOT_{action}_WEBHOOK_KEY"])
    stamp = str(int(time.time()))
    message = f"krellbot-ops-1\nPOST\n{path}\n{stamp}\n{tag}".encode("ascii")
    headers = {
        "X-Krell-Time": stamp,
        "X-Krell-State": tag,
        "X-Krell-Signature": hmac.new(key, message, "sha256").hexdigest(),
    }
    conn = HTTPConnection("127.0.0.1", 9985, timeout=10)
    try:
        conn.request("POST", path, headers=headers)
        reply = conn.getresponse()
        if reply.status != 200:
            raise RuntimeError(reply.status)
        return json.loads(reply.read())
    finally:
        conn.close()

state = post("/v1/paper/status", "STATUS")
print(state)
```

Status gives the time, entry freeze, generation, listener instance, latest
scheduler heartbeat and presence of a recorded scheduler error. A missing
heartbeat is unknown. Absence of an error does not prove a successful check.
A null generation means the local freeze evidence needs attention.

## Freeze new entries

After verifying this status and deciding to freeze, run the following with
the same helper and state. This rejects a stale generation, including after
a local freeze and release or a listener restart.

```python
if state["frozen"] is False and state["generation"] is not None:
    tag = f"{state['instance']}.{state['generation']}"
    print(post("/v1/paper/freeze", "FREEZE", tag))
```

This invokes the local entry freeze. Existing protective exits, settlement and
manual closes continue. Only the local operator can release the freeze. There
is no remote arm, trade, release or settings command. A home carrying live
state cannot be frozen this way.

If the reply is lost, refused or uncertain, check status before acting.
403 indicates a denied request, 409 a conflicting freeze state or busy lock,
429 a rate limit and 503 an unavailable service or write. A partial write
can still leave a freeze engaged. Never automatically repeat a command.

The signed freeze and a local paper loss check share the entry lock. If a
loss freezes entries while a remote request is waiting, that request returns
409. The original loss reason and generation stay in place.
