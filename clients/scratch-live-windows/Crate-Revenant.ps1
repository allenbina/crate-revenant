# Launch the Scratch Live companion. Set CRATE_REVENANT_TOKEN first if the server uses an API token.
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $here ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $python)) {
    python -m venv (Join-Path $here ".venv")
    & (Join-Path $here ".venv\Scripts\python.exe") -m pip install -q -r (Join-Path $here "requirements.txt")
}
Start-Process $python -ArgumentList "`"$(Join-Path $here 'companion.py')`"", "--server", $(if ($env:CRATE_REVENANT_SERVER) { $env:CRATE_REVENANT_SERVER } else { "http://127.0.0.1:8080" })

