//! The shell's own settings in `%LOCALAPPDATA%\Student Workspace\settings.json`:
//! the remembered workspace and the update check. Nothing here is a workspace file.

use serde::{Deserialize, Serialize};
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

/// Checks for updates run at most this often, on launch.
pub const UPDATE_INTERVAL_SECONDS: u64 = 24 * 60 * 60;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct Settings {
    /// The last workspace opened, reopened on the next launch.
    pub workspace: Option<PathBuf>,
    /// Whether the app looks for updates on launch.
    pub check_updates: bool,
    /// When it last looked, in seconds since 1970.
    pub last_update_check: Option<u64>,
}

impl Default for Settings {
    fn default() -> Self {
        Settings {
            workspace: None,
            check_updates: true,
            last_update_check: None,
        }
    }
}

impl Settings {
    /// Reads the settings, or the defaults when the file is missing or unreadable.
    pub fn load(folder: &Path) -> Settings {
        fs::read(folder.join("settings.json"))
            .ok()
            .and_then(|bytes| serde_json::from_slice(&bytes).ok())
            .unwrap_or_default()
    }

    /// Writes the settings atomically.
    pub fn save(&self, folder: &Path) -> io::Result<()> {
        fs::create_dir_all(folder)?;
        let target = folder.join("settings.json");
        let temporary = folder.join("settings.json.tmp");
        fs::write(&temporary, serde_json::to_vec_pretty(self)?)?;
        fs::rename(&temporary, &target)
    }

    /// Whether the automatic check should run now.
    pub fn update_check_due(&self, now: u64) -> bool {
        self.check_updates
            && self
                .last_update_check
                .is_none_or(|last| now.saturating_sub(last) >= UPDATE_INTERVAL_SECONDS)
    }
}

/// `%LOCALAPPDATA%\Student Workspace`: settings, logs and the window's WebView2 data.
pub fn data_folder() -> PathBuf {
    let local = std::env::var_os("LOCALAPPDATA")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    local.join("Student Workspace")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temporary_folder(name: &str) -> PathBuf {
        let folder = std::env::temp_dir().join(format!("sw-settings-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&folder);
        folder
    }

    #[test]
    fn missing_or_broken_settings_fall_back_to_defaults() {
        let folder = temporary_folder("missing");
        assert_eq!(Settings::load(&folder), Settings::default());
        fs::create_dir_all(&folder).unwrap();
        fs::write(folder.join("settings.json"), b"{not json").unwrap();
        assert_eq!(Settings::load(&folder), Settings::default());
        fs::remove_dir_all(&folder).unwrap();
    }

    #[test]
    fn settings_round_trip() {
        let folder = temporary_folder("round-trip");
        let settings = Settings {
            workspace: Some(PathBuf::from(r"C:\Synthetic\Student Workspace")),
            check_updates: false,
            last_update_check: Some(42),
        };
        settings.save(&folder).unwrap();
        assert_eq!(Settings::load(&folder), settings);
        assert!(!folder.join("settings.json.tmp").exists());
        fs::remove_dir_all(&folder).unwrap();
    }

    #[test]
    fn the_update_check_runs_at_most_daily_and_never_when_off() {
        let mut settings = Settings::default();
        assert!(settings.update_check_due(1_000));
        settings.last_update_check = Some(1_000);
        assert!(!settings.update_check_due(1_000 + UPDATE_INTERVAL_SECONDS - 1));
        assert!(settings.update_check_due(1_000 + UPDATE_INTERVAL_SECONDS));
        settings.check_updates = false;
        assert!(!settings.update_check_due(u64::MAX));
    }
}
