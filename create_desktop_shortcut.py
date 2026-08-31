import os
import sys
import subprocess

def create_shortcut():
    project_dir = os.path.abspath(os.path.dirname(__file__))
    icon_path = os.path.join(project_dir, "sentrix_icon.ico")
    bat_path = os.path.join(project_dir, "Sentrix.bat")
    
    # Get user desktop path
    desktop_dir = os.path.join(os.path.expanduser("~"), "Desktop")
    shortcut_path = os.path.join(desktop_dir, "Sentrix.lnk")
    
    # PowerShell script to create the shortcut
    ps_cmd = f"""
    $WshShell = New-Object -ComObject WScript.Shell;
    $Shortcut = $WshShell.CreateShortcut('{shortcut_path}');
    $Shortcut.TargetPath = '{bat_path}';
    $Shortcut.WorkingDirectory = '{project_dir}';
    $Shortcut.IconLocation = '{icon_path},0';
    $Shortcut.Description = 'Sentrix - AI Vehicle & Number Plate Detection System';
    $Shortcut.Save();
    """
    
    try:
        res = subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], capture_output=True, text=True)
        if res.returncode == 0 and os.path.exists(shortcut_path):
            print(f"[SUCCESS] Desktop shortcut created successfully at: {shortcut_path}")
            return True
        else:
            print(f"[WARNING] PowerShell error: {res.stderr}")
            return False
    except Exception as e:
        print(f"[ERROR] Failed to create shortcut: {e}")
        return False

if __name__ == "__main__":
    create_shortcut()
