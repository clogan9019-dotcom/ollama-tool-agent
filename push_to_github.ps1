param(
    [string]$RepoName = "ollama-tool-agent",
    [ValidateSet("public", "private")]
    [string]$Visibility = "public",
    [string]$CommitMessage = "Update Ollama tool agent"
)

$ErrorActionPreference = "Stop"

Write-Host "== Ollama Tool Agent GitHub Push Helper ==" -ForegroundColor Cyan

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    throw "git was not found. Install Git for Windows: https://git-scm.com/download/win"
}
if (-not (Get-Command gh -ErrorAction SilentlyContinue)) {
    throw "gh was not found. Install GitHub CLI: winget install --id GitHub.cli"
}

try {
    gh auth status | Out-Null
} catch {
    Write-Host "GitHub CLI is not logged in. Starting login..." -ForegroundColor Yellow
    gh auth login
}

if (-not (Test-Path ".git")) {
    git init
}

git branch -M main

git add .

$status = git status --porcelain
if ($status) {
    git commit -m $CommitMessage
} else {
    Write-Host "No file changes to commit." -ForegroundColor Yellow
}

$hasOrigin = $false
try {
    git remote get-url origin | Out-Null
    $hasOrigin = $true
} catch {
    $hasOrigin = $false
}

if (-not $hasOrigin) {
    if ($Visibility -eq "private") {
        gh repo create $RepoName --private --source=. --remote=origin --push
    } else {
        gh repo create $RepoName --public --source=. --remote=origin --push
    }
} else {
    git push -u origin main
}

Write-Host "Done." -ForegroundColor Green
