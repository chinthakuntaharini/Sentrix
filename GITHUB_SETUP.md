# GitHub Repository Setup Guide

This guide helps you create and upload the Sentrix project to GitHub using GitHub CLI.

## Quick Setup (Automated)

Run the setup script:
```cmd
setup_github.bat
```

This will automatically:
1. Authenticate with GitHub
2. Create the repository
3. Initialize git
4. Upload all files
5. Set up remote tracking

## Manual Setup Steps

### Step 1: Authenticate GitHub CLI
```cmd
gh auth login
```
- Choose "GitHub.com"
- Choose "HTTPS" 
- Choose "Login with a web browser"
- Copy the one-time code and paste in browser
- Complete authentication

### Step 2: Create Repository
```cmd
gh repo create Sentrix --public --description "AI-Powered Real-Time Vehicle Identification & Surveillance System"
```

### Step 3: Initialize Git Repository
```cmd
git init
git add .
git commit -m "Initial commit - Sentrix AI Vehicle Surveillance System"
```

### Step 4: Connect to GitHub
```cmd
# Get your GitHub username
gh api user --jq .login

# Add remote (replace YOUR_USERNAME)
git remote add origin https://github.com/YOUR_USERNAME/Sentrix.git

# Push to GitHub
git branch -M main
git push -u origin main
```

## Verify Setup

After setup, verify everything is working:

```cmd
# Check git status
git status

# Check remote connection
git remote -v

# View repository on GitHub
gh repo view --web
```

## Common Issues & Solutions

### GitHub CLI Not Found
```cmd
# Refresh PATH
$env:PATH = [System.Environment]::GetEnvironmentVariable("PATH","Machine") + ";" + [System.Environment]::GetEnvironmentVariable("PATH","User")
```

### Authentication Issues
```cmd
# Re-authenticate
gh auth logout
gh auth login
```

### Git Not Initialized
```cmd
# Initialize git if not done
git init
git config user.name "Your Name"
git config user.email "your.email@example.com"
```

### Repository Already Exists
```cmd
# Delete and recreate (if needed)
gh repo delete Sentrix --confirm
gh repo create Sentrix --public --description "AI-Powered Real-Time Vehicle Identification & Surveillance System"
```

## Repository Settings

After creating the repository, consider these settings:

### Branch Protection
```cmd
# Protect main branch
gh api repos/:owner/:repo/branches/main/protection \
  --method PUT \
  --field required_status_checks='{"strict":true,"contexts":[]}' \
  --field enforce_admins=true \
  --field required_pull_request_reviews='{"required_approving_review_count":1}' \
  --field restrictions=null
```

### Topics and Description
```cmd
# Add topics to your repository
gh repo edit --add-topic ai
gh repo edit --add-topic computer-vision
gh repo edit --add-topic surveillance
gh repo edit --add-topic yolov8
gh repo edit --add-topic license-plate-recognition
gh repo edit --add-topic vehicle-detection
gh repo edit --add-topic python
gh repo edit --add-topic flask
gh repo edit --add-topic opencv
```

### Enable Features
```cmd
# Enable issues and wiki
gh repo edit --enable-issues --enable-wiki
```

## Useful GitHub CLI Commands

### Repository Management
```cmd
# View repository details
gh repo view

# Open repository in browser  
gh repo view --web

# Clone repository
gh repo clone Sentrix

# List your repositories
gh repo list
```

### Issues Management
```cmd
# Create an issue
gh issue create --title "Feature Request" --body "Description"

# List issues
gh issue list

# View specific issue
gh issue view 1
```

### Pull Requests
```cmd
# Create pull request
gh pr create --title "Feature" --body "Description"

# List pull requests
gh pr list

# Merge pull request
gh pr merge 1
```

### Releases
```cmd
# Create a release
gh release create v1.0.0 --title "Sentrix v1.0.0" --notes "Initial release"

# List releases
gh release list
```

## Next Steps

After setting up your repository:

1. **Add README badges** with build status, license, etc.
2. **Set up GitHub Actions** for CI/CD
3. **Create issues** for feature requests and bugs
4. **Add collaborators** if working with a team
5. **Set up branch protection rules**
6. **Configure security alerts** and dependency scanning

## Support

If you encounter issues:
- Check [GitHub CLI documentation](https://cli.github.com/manual/)
- View GitHub CLI help: `gh help`
- Contact support through GitHub issues