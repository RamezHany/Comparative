#requires -Version 5.1

<#
.SYNOPSIS
Starts the Local LLM Benchmark & Comparison Tool backend and frontend together.

.DESCRIPTION
Launches the FastAPI backend on 127.0.0.1:8000 and the Next.js frontend on
127.0.0.1:3000. Both child processes are stopped together when either one exits
or when this script is interrupted with Ctrl+C.

.PARAMETER Prod
Build the frontend first, then serve the production build with `next start`
instead of the development server.
#>
[CmdletBinding()]
param(
    [switch]$Prod
)

$ErrorActionPreference = 'Stop'

$repoRoot = $PSScriptRoot
$backendDir = Join-Path $repoRoot 'backend'

function Assert-Command {
    param([string]$Name)
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "Required command '$Name' was not found on PATH."
    }
}

function Stop-ChildTree {
    param(
        [System.Diagnostics.Process]$Process,
        [string]$Label
    )
    if ($null -eq $Process) {
        return
    }
    try {
        $Process.Refresh()
    }
    catch {
        # The process object may already be gone; treat that as stopped.
    }
    if ($Process.HasExited) {
        return
    }
    Write-Host "Stopping $Label (PID $($Process.Id))..."
    # /T also stops the descendant started by npm (next dev / next start).
    & taskkill /PID $Process.Id /T /F 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        try {
            $Process.Kill()
        }
        catch {
            Write-Warning "Could not stop $Label (PID $($Process.Id)): $($_.Exception.Message)"
        }
    }
}

Assert-Command 'python'
Assert-Command 'npm.cmd'

Set-Location $repoRoot

$npmCli = (Get-Command 'npm.cmd').Source
$frontendArgs = @(
    '--prefix', 'frontend',
    'run', 'dev',
    '--', '--hostname', '127.0.0.1', '--port', '3000'
)

$backendProcess = $null
$frontendProcess = $null

try {
    if ($Prod) {
        Write-Host 'Building the production frontend bundle...'
        Push-Location (Join-Path $repoRoot 'frontend')
        try {
            & $npmCli run build
            if ($LASTEXITCODE -ne 0) {
                throw "Frontend build failed with exit code $LASTEXITCODE."
            }
        }
        finally {
            Pop-Location
        }
        $frontendArgs = @(
            '--prefix', 'frontend',
            'run', 'start',
            '--', '--hostname', '127.0.0.1', '--port', '3000'
        )
    }

    $backendProcess = Start-Process -FilePath 'python' `
        -ArgumentList @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000') `
        -WorkingDirectory $backendDir `
        -PassThru -NoNewWindow

    $frontendProcess = Start-Process -FilePath $npmCli `
        -ArgumentList $frontendArgs `
        -WorkingDirectory $repoRoot `
        -PassThru -NoNewWindow

    Write-Host ''
    Write-Host "Backend:  http://127.0.0.1:8000  (PID $($backendProcess.Id))"
    Write-Host "Frontend: http://127.0.0.1:3000  (PID $($frontendProcess.Id))"
    Write-Host 'Press Ctrl+C to stop both servers.'
    Write-Host ''

    while ($true) {
        Start-Sleep -Milliseconds 500
        $backendProcess.Refresh()
        $frontendProcess.Refresh()
        if ($backendProcess.HasExited -or $frontendProcess.HasExited) {
            break
        }
    }

    if ($backendProcess.HasExited) {
        Write-Warning "Backend exited with code $($backendProcess.ExitCode)."
    }
    if ($frontendProcess.HasExited) {
        Write-Warning "Frontend exited with code $($frontendProcess.ExitCode)."
    }
}
finally {
    Stop-ChildTree -Process $backendProcess -Label 'backend'
    Stop-ChildTree -Process $frontendProcess -Label 'frontend'
}
