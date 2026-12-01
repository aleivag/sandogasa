// SPDX-License-Identifier: Apache-2.0 OR MIT

//! `dbranch update --stage upload` for a non-maintainer upload,
//! against stub `rmadison` and `dput`. Each run's `PATH` holds only
//! the stubs and git, so nothing reaches the network or the archive.

use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

const CONTROL: &str = "\
Source: libdeflate
Maintainer: Deflate Team <libdeflate@packages.debian.org>
Uploaders: Nick Black <dankamongmen@gmail.com>,
           Andrea Pappacoda <tachi@debian.org>

Package: libdeflate0
Architecture: any
";

/// A libdeflate packaging repository whose top entry is `version`,
/// starting with `first` and signed by `signer`, with its source
/// `.changes` beside it.
fn fixture(version: &str, first: &str, signer: &str) -> tempfile::TempDir {
    let dir = tempfile::tempdir().unwrap();
    let p = &dir.path().join("libdeflate");
    std::fs::create_dir_all(p.join("debian")).unwrap();
    let git = |args: &[&str]| {
        assert!(
            Command::new("git")
                .args(args)
                .current_dir(p)
                .status()
                .unwrap()
                .success()
        );
    };
    git(&["init", "-q", "-b", "fix-ftbfs"]);
    git(&["config", "user.name", "T"]);
    git(&["config", "user.email", "t@x"]);
    git(&["config", "commit.gpgsign", "false"]);
    std::fs::write(
        p.join("debian/changelog"),
        format!(
            "libdeflate ({version}) unstable; urgency=medium\n\n  * {first}\n  \
             * Fix FTBFS with glibc 2.43 (Closes: #1145454).\n\n \
             -- {signer}  Fri, 13 Nov 2026 21:19:42 +0000\n"
        ),
    )
    .unwrap();
    std::fs::write(p.join("debian/control"), CONTROL).unwrap();
    git(&["add", "-A"]);
    git(&["commit", "-qm", "init"]);
    std::fs::write(
        dir.path()
            .join(format!("libdeflate_{version}_source.changes")),
        "Files:\n libdeflate_1.25-1.1.dsc\n",
    )
    .unwrap();
    dir
}

/// The libdeflate NMU as it was prepared for #1145454.
fn nmu() -> tempfile::TempDir {
    fixture(
        "1.25-1.1",
        "Non-maintainer upload.",
        "Michel Lind <michel@michel-slm.name>",
    )
}

/// Stub `rmadison` (knowing libdeflate) and `dput`, recording calls,
/// plus git.
fn stubs(state: &Path) -> tempfile::TempDir {
    use std::os::unix::fs::PermissionsExt;
    let dir = tempfile::tempdir().unwrap();
    let calls = state.join("calls");
    let calls = calls.display();
    let tools = [
        (
            "rmadison",
            "printf 'libdeflate | 1.25-1 | unstable | source\\n\
             libdeflate0 | 1.25-1 | unstable | amd64\\n'"
                .to_string(),
        ),
        ("dput", format!("echo \"dput $*\" >> {calls}")),
    ];
    for (name, body) in tools {
        let path = dir.path().join(name);
        std::fs::write(&path, format!("#!/bin/sh\n{body}\n")).unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
    }
    std::os::unix::fs::symlink(which("git"), dir.path().join("git")).unwrap();
    dir
}

fn which(name: &str) -> PathBuf {
    std::env::split_paths(&std::env::var_os("PATH").unwrap())
        .map(|d| d.join(name))
        .find(|p| p.is_file())
        .unwrap_or_else(|| panic!("{name} not found"))
}

/// Run `dbranch update --stage upload` with `extra` arguments (an
/// explicit `--upload-target`, or `--dry-run`, keeps the run off the
/// Debian-host check), returning success, the output and the calls.
fn upload(dir: &tempfile::TempDir, extra: &[&str]) -> (bool, String, String) {
    let bin = stubs(dir.path());
    let out = Command::new(env!("CARGO_BIN_EXE_dbranch"))
        .args(["--no-defaults", "update", "--stage", "upload"])
        .args(extra)
        .current_dir(dir.path().join("libdeflate"))
        .env("PATH", bin.path())
        .env("HOME", dir.path())
        .env("XDG_CONFIG_HOME", dir.path())
        .env("NO_COLOR", "1")
        .stdin(Stdio::null())
        .output()
        .unwrap();
    let calls = std::fs::read_to_string(dir.path().join("calls")).unwrap_or_default();
    let text = format!(
        "{}{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
    (out.status.success(), text, calls)
}

const CHANGES: &str = "../libdeflate_1.25-1.1_source.changes";

#[test]
fn an_nmu_goes_to_delayed_and_prints_the_bug_steps() {
    let dir = nmu();
    let (ok, out, calls) = upload(&dir, &["--upload-target", "ftp-master", "--delayed", "2"]);
    assert!(ok, "{out}");
    assert!(
        out.contains(
            "libdeflate 1.25-1.1 is a non-maintainer upload: michel@michel-slm.name \
             is not in Maintainer or Uploaders"
        ),
        "{out}"
    );
    assert!(!out.contains("not an NMU version"), "{out}");
    assert!(!out.contains("should start with"), "{out}");
    assert_eq!(
        calls.trim(),
        format!("dput --delayed 2 ftp-master {CHANGES}")
    );
    assert!(out.contains("bts tag 1145454 + pending"), "{out}");
    assert!(out.contains("To: 1145454@bugs.debian.org"), "{out}");
    assert!(out.contains("uploaded to DELAYED/2"), "{out}");
}

#[test]
fn an_nmu_without_a_delay_and_no_terminal_is_refused() {
    let dir = nmu();
    let (ok, out, calls) = upload(&dir, &["--upload-target", "ftp-master"]);
    assert!(!ok);
    assert!(
        out.contains("--delayed none to upload with no delay"),
        "{out}"
    );
    assert!(calls.is_empty(), "{calls}");
}

#[test]
fn delayed_none_uploads_an_nmu_straight_away() {
    let dir = nmu();
    let (ok, out, calls) = upload(
        &dir,
        &["--upload-target", "ftp-master", "--delayed", "none"],
    );
    assert!(ok, "{out}");
    assert_eq!(calls.trim(), format!("dput ftp-master {CHANGES}"));
    assert!(out.contains("bts tag 1145454 + pending"), "{out}");
    assert!(!out.contains("DELAYED/"), "{out}");
}

#[test]
fn a_dry_run_notes_the_question_it_would_ask() {
    let dir = nmu();
    let (ok, out, calls) = upload(&dir, &["--dry-run"]);
    assert!(ok, "{out}");
    assert!(
        out.contains("a real run asks how long the NMU waits"),
        "{out}"
    );
    assert!(calls.is_empty(), "{calls}");

    let (ok, out, _) = upload(&dir, &["--dry-run", "--delayed", "5"]);
    assert!(ok, "{out}");
    assert!(
        out.contains(&format!("dput --delayed 5 {CHANGES}")),
        "{out}"
    );
}

#[test]
fn a_maintainer_upload_can_still_be_delayed() {
    let dir = fixture(
        "1.25-2",
        "Fix FTBFS.",
        "Andrea Pappacoda <tachi@debian.org>",
    );
    let (ok, out, calls) = upload(&dir, &["--upload-target", "ftp-master", "--delayed", "3"]);
    assert!(ok, "{out}");
    assert!(!out.contains("non-maintainer"), "{out}");
    assert!(!out.contains("bts tag"), "{out}");
    assert!(
        calls.contains("dput --delayed 3 ftp-master ../libdeflate_1.25-2_source.changes"),
        "{calls}"
    );
}

#[test]
fn delayed_needs_the_archive() {
    let dir = nmu();
    let (ok, out, calls) = upload(&dir, &["--upload-target", "mentors", "--delayed", "2"]);
    assert!(!ok);
    assert!(
        out.contains("DELAYED queue, which this destination does not have"),
        "{out}"
    );
    assert!(calls.is_empty(), "{calls}");
}

#[test]
fn an_nmu_that_does_not_look_like_one_is_warned_about() {
    let dir = fixture(
        "1.25-2",
        "Fix FTBFS.",
        "Michel Lind <michel@michel-slm.name>",
    );
    let (ok, out, _) = upload(&dir, &["--upload-target", "ftp-master", "--delayed", "2"]);
    assert!(ok, "{out}");
    assert!(out.contains("1.25-2 is not an NMU version"), "{out}");
    assert!(out.contains("\"* Non-maintainer upload.\""), "{out}");
}

#[test]
fn an_nmu_to_mentors_needs_no_delay_and_gets_no_bug_steps() {
    let dir = nmu();
    let (ok, out, calls) = upload(&dir, &["--upload-target", "mentors"]);
    assert!(ok, "{out}");
    assert!(out.contains("non-maintainer upload"), "{out}");
    assert_eq!(calls.trim(), format!("dput mentors {CHANGES}"));
    assert!(!out.contains("bts tag"), "{out}");
}

#[test]
fn a_team_upload_is_not_treated_as_an_nmu() {
    let dir = fixture("1.25-2", "Team upload.", "Someone <member@x>");
    let (ok, out, calls) = upload(&dir, &["--upload-target", "ftp-master"]);
    assert!(ok, "{out}");
    assert!(!out.contains("non-maintainer"), "{out}");
    assert!(calls.contains("dput ftp-master"), "{calls}");
}

#[test]
fn delayed_without_the_upload_stage_is_warned_about() {
    let dir = nmu();
    let bin = stubs(dir.path());
    let out = Command::new(env!("CARGO_BIN_EXE_dbranch"))
        .args([
            "--no-defaults",
            "update",
            "--stage",
            "lint",
            "--dry-run",
            "--delayed",
            "2",
        ])
        .current_dir(dir.path().join("libdeflate"))
        .env("PATH", bin.path())
        .env("HOME", dir.path())
        .env("NO_COLOR", "1")
        .stdin(Stdio::null())
        .output()
        .unwrap();
    let text = String::from_utf8_lossy(&out.stderr);
    assert!(
        text.contains("--delayed applies to the upload stage"),
        "{text}"
    );
}
