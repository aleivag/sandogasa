// SPDX-License-Identifier: Apache-2.0 OR MIT

//! Recognize a non-maintainer upload and what its upload needs.
//!
//! An upload is an NMU when the person who signs its changelog entry
//! is neither the `Maintainer` nor one of the `Uploaders`, which is
//! the test `dch` applies too. The Developer's Reference ("When and
//! how to do an NMU") then asks for an NMU version (`1.25-1.1`, or
//! `+nmu1` for a native package), an entry starting "Non-maintainer
//! upload.", usually a DELAYED upload, and, on each bug it closes, the
//! debdiff and a note that the upload is waiting in DELAYED.

/// How long an upload waits in the DELAYED queue.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Delay {
    /// Straight to the archive, with no DELAYED queue.
    None,
    /// `DELAYED/<days>`, 0 to 15. A delay of 0 still goes through the
    /// queue, which differs from no delay at all.
    Days(u8),
}

/// What the top changelog entry says about an NMU.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Nmu {
    /// The address that signs the entry.
    pub signer: String,
    /// Bug numbers the entry closes.
    pub closes: Vec<u32>,
    /// What the entry does differently from an NMU's: the version or
    /// the first line. Empty when it follows the reference.
    pub problems: Vec<String>,
}

/// The longest delay the DELAYED queue offers.
pub const MAX_DELAY: u8 = 15;

/// Parse `--delayed`: a number of days from 0 to 15, or `none`.
pub fn parse_delay(value: &str) -> Result<Delay, String> {
    if value.eq_ignore_ascii_case("none") {
        return Ok(Delay::None);
    }
    match value.parse::<u8>() {
        Ok(days) if days <= MAX_DELAY => Ok(Delay::Days(days)),
        _ => Err(format!(
            "expected a number of days from 0 to {MAX_DELAY}, or none; got '{value}'"
        )),
    }
}

/// Read the top changelog entry and `debian/control`, and say whether
/// the upload is an NMU. `None` when it is the maintainer's or an
/// uploader's own, a team upload (an entry starting "Team upload.",
/// made by a member of the maintaining team who isn't listed), or when
/// the entry has no signer to compare.
pub fn detect(changelog: &str, control: &str) -> Option<Nmu> {
    let entry = top_entry(changelog);
    let signer = signer(&entry)?;
    let maintainers = maintainer_emails(control);
    if maintainers.is_empty() || maintainers.iter().any(|m| m.eq_ignore_ascii_case(&signer)) {
        return None;
    }
    let first_line = entry
        .iter()
        .skip(1)
        .map(|l| l.trim().trim_start_matches("* "))
        .find(|l| !l.is_empty())
        .unwrap_or_default();
    if first_line == "Team upload." {
        return None;
    }
    let mut problems = Vec::new();
    let version = entry
        .first()
        .and_then(|header| header.split_once('(')?.1.split_once(')'))
        .map(|(version, _)| version.to_string())
        .unwrap_or_default();
    if let Some(problem) = version_problem(&version) {
        problems.push(problem);
    }
    if first_line != "Non-maintainer upload." {
        problems.push("its entry should start with \"* Non-maintainer upload.\"".to_string());
    }
    Some(Nmu {
        signer,
        closes: closes(&entry.join("\n")),
        problems,
    })
}

/// The commands and mail to do on the bug tracker after an NMU is
/// uploaded, for a person to run. An upload with no delay is in the
/// archive already, so it gets no DELAYED note, only the tag.
pub fn followup(nmu: &Nmu, package: &str, version: &str, delay: Delay) -> Vec<String> {
    let mut lines = Vec::new();
    if nmu.closes.is_empty() {
        return lines;
    }
    for bug in &nmu.closes {
        lines.push(format!("bts tag {bug} + pending"));
    }
    if let Delay::Days(days) = delay {
        let to = nmu
            .closes
            .iter()
            .map(|bug| format!("{bug}@bugs.debian.org"))
            .collect::<Vec<_>>()
            .join(", ");
        lines.push(format!("To: {to}"));
        lines.push(format!(
            "Subject: {package} {version} uploaded to DELAYED/{days}"
        ));
        lines.push(String::new());
        let note = format!(
            "I've uploaded an NMU of {package} ({version}) to DELAYED/{days}, \
             with the changes in the debdiff sent earlier. Please tell me if I \
             should delay it longer or cancel it."
        );
        lines.extend(wrap(&note, MAIL_WIDTH));
    }
    lines
}

/// The width a mail body is wrapped at, leaving room for `> ` quoting
/// in replies.
const MAIL_WIDTH: usize = 68;

/// Wrap `text` at word boundaries to lines of at most `width`
/// characters (a longer word gets a line of its own).
fn wrap(text: &str, width: usize) -> Vec<String> {
    let mut lines = Vec::new();
    let mut line = String::new();
    for word in text.split_whitespace() {
        if !line.is_empty() && line.len() + 1 + word.len() > width {
            lines.push(std::mem::take(&mut line));
        }
        if !line.is_empty() {
            line.push(' ');
        }
        line.push_str(word);
    }
    if !line.is_empty() {
        lines.push(line);
    }
    lines
}

/// The header, body and trailer of the top changelog entry, as lines.
fn top_entry(changelog: &str) -> Vec<&str> {
    let mut entry = Vec::new();
    for line in changelog.lines() {
        if entry.is_empty() && line.trim().is_empty() {
            continue;
        }
        entry.push(line);
        if line.starts_with(" -- ") {
            break;
        }
    }
    entry
}

/// The address in the entry's ` -- Name <address>  date` trailer.
fn signer(entry: &[&str]) -> Option<String> {
    let trailer = entry.last()?.strip_prefix(" -- ")?;
    angle_addresses(trailer).into_iter().next()
}

/// The addresses in the source stanza's `Maintainer` and `Uploaders`
/// fields, `Uploaders` continuation lines included.
fn maintainer_emails(control: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut in_field = false;
    for line in control.lines() {
        if line.trim().is_empty() {
            break; // the end of the source stanza
        }
        if line.starts_with('#') {
            continue; // a comment, which may sit inside a field
        }
        if line.starts_with([' ', '\t']) {
            if in_field {
                out.extend(angle_addresses(line));
            }
            continue;
        }
        let field = line.split_once(':').map(|(f, _)| f.trim());
        in_field = field.is_some_and(|f| {
            f.eq_ignore_ascii_case("Maintainer") || f.eq_ignore_ascii_case("Uploaders")
        });
        if in_field {
            out.extend(angle_addresses(line));
        }
    }
    out
}

/// Every `<address>` in a line.
fn angle_addresses(line: &str) -> Vec<String> {
    line.split('<')
        .skip(1)
        .filter_map(|part| part.split_once('>'))
        .map(|(address, _)| address.trim().to_string())
        .collect()
}

/// Why a version isn't an NMU's, or `None` when it is: a non-native
/// package's Debian revision gains a `.N` (`1.25-1.1`, or `-0.1` for a
/// new upstream version), a native package's version a `+nmuN`.
fn version_problem(version: &str) -> Option<String> {
    let ok = match version.rsplit_once('-') {
        Some((_, revision)) => revision.contains('.'),
        None => version.contains("+nmu"),
    };
    (!ok).then(|| {
        format!(
            "its version {version} is not an NMU version (1.2-3.1, or 1.2+nmu1 for \
             a native package)"
        )
    })
}

/// The bug numbers in an entry's `Closes:` statements, in order and
/// without repeats (`Closes: #1, #2`, also written `closes: bug#3`).
fn closes(text: &str) -> Vec<u32> {
    let mut bugs = Vec::new();
    let lower = text.to_ascii_lowercase();
    let mut rest = lower.as_str();
    while let Some(at) = rest.find("closes:") {
        rest = &rest[at + "closes:".len()..];
        let mut list = rest;
        loop {
            let trimmed = list.trim_start();
            let trimmed = trimmed.strip_prefix("bug").unwrap_or(trimmed);
            let trimmed = trimmed.strip_prefix('#').unwrap_or(trimmed).trim_start();
            let digits: String = trimmed.chars().take_while(char::is_ascii_digit).collect();
            let Ok(bug) = digits.parse::<u32>() else {
                break;
            };
            if !bugs.contains(&bug) {
                bugs.push(bug);
            }
            list = &trimmed[digits.len()..];
            match list.trim_start().strip_prefix(',') {
                Some(after) => list = after,
                None => break,
            }
        }
    }
    bugs
}

#[cfg(test)]
mod tests {
    use super::*;

    const CONTROL: &str = "\
Source: libdeflate
Maintainer: Deflate Team <libdeflate@packages.debian.org>
Uploaders: Nick Black <dankamongmen@gmail.com>,
           Andrea Pappacoda <tachi@debian.org>
Section: libs

Package: libdeflate0
Maintainer: Not The Source <other@example.org>
";

    fn changelog(version: &str, first: &str, signer: &str) -> String {
        format!(
            "libdeflate ({version}) unstable; urgency=medium\n\n  * {first}\n  \
             * Backport upstream's fix\n    for FTBFS with glibc 2.43 (Closes: #1145454).\n\n \
             -- {signer}  Fri, 13 Nov 2026 21:19:42 +0000\n\n\
             libdeflate (1.25-1) unstable; urgency=medium\n\n  * New upstream release.\n\n \
             -- Andrea Pappacoda <tachi@debian.org>  Sun, 01 Jun 2026 10:00:00 +0000\n"
        )
    }

    #[test]
    fn wrap_breaks_at_words() {
        assert_eq!(wrap("aa bb cc", 5), ["aa bb", "cc"]);
        assert_eq!(wrap("toolongword x", 4), ["toolongword", "x"]);
        assert!(wrap("", 10).is_empty());
    }

    #[test]
    fn parse_delay_takes_days_or_none() {
        assert_eq!(parse_delay("2"), Ok(Delay::Days(2)));
        assert_eq!(parse_delay("0"), Ok(Delay::Days(0)));
        assert_eq!(parse_delay("15"), Ok(Delay::Days(15)));
        assert_eq!(parse_delay("None"), Ok(Delay::None));
        assert!(parse_delay("16").unwrap_err().contains("0 to 15"));
        assert!(parse_delay("-1").is_err());
        assert!(parse_delay("soon").is_err());
    }

    #[test]
    fn someone_outside_maintainer_and_uploaders_makes_an_nmu() {
        let text = changelog(
            "1.25-1.1",
            "Non-maintainer upload.",
            "Michel Lind <michel@michel-slm.name>",
        );
        let nmu = detect(&text, CONTROL).unwrap();
        assert_eq!(nmu.signer, "michel@michel-slm.name");
        assert_eq!(nmu.closes, [1145454]);
        assert!(nmu.problems.is_empty(), "{:?}", nmu.problems);
    }

    #[test]
    fn an_uploader_or_the_maintainer_is_not_an_nmu() {
        for signer in [
            "Andrea Pappacoda <TACHI@debian.org>",
            "Deflate Team <libdeflate@packages.debian.org>",
        ] {
            let text = changelog("1.25-2", "New upstream release.", signer);
            assert_eq!(detect(&text, CONTROL), None, "{signer}");
        }
        // A binary stanza's Maintainer is not the source's.
        let text = changelog("1.25-1.1", "Fix.", "Not The Source <other@example.org>");
        assert!(detect(&text, CONTROL).is_some());
    }

    #[test]
    fn a_team_upload_is_not_an_nmu() {
        let text = changelog("1.25-2", "Team upload.", "M <member@x>");
        assert_eq!(detect(&text, CONTROL), None);
    }

    #[test]
    fn a_comment_inside_uploaders_keeps_the_rest() {
        let control = "Source: x\nMaintainer: T <t@x>\nUploaders: A <a@x>,\n\
                       # B retired\n C <c@x>\n";
        let text = changelog("1.25-2", "Fix.", "C <c@x>");
        assert_eq!(detect(&text, control), None);
    }

    #[test]
    fn nothing_to_compare_is_not_an_nmu() {
        let text = changelog("1.25-1.1", "Fix.", "Michel Lind <michel@michel-slm.name>");
        assert_eq!(detect(&text, "Source: libdeflate\n"), None);
        assert_eq!(detect("libdeflate (1.0-1) unstable\n", CONTROL), None);
    }

    #[test]
    fn a_wrong_version_or_first_line_is_reported() {
        let text = changelog("1.25-2", "Fix the build.", "M <m@x>");
        let nmu = detect(&text, CONTROL).unwrap();
        assert_eq!(nmu.problems.len(), 2, "{:?}", nmu.problems);
        assert!(nmu.problems[0].contains("1.25-2 is not an NMU version"));
        assert!(nmu.problems[1].contains("Non-maintainer upload."));
    }

    #[test]
    fn nmu_versions() {
        assert_eq!(version_problem("1.25-1.1"), None);
        assert_eq!(version_problem("1.26-0.1"), None);
        assert_eq!(version_problem("2:1.0-3.2"), None);
        assert_eq!(version_problem("0.4+nmu1"), None);
        assert!(version_problem("0.4").is_some());
        assert!(version_problem("1.0-2").is_some());
    }

    #[test]
    fn closes_reads_every_form_once() {
        assert_eq!(
            closes("(Closes: #1, #2)\n  * x (closes: bug#3, 2)\n  * Closes:#4 and #5"),
            [1, 2, 3, 4]
        );
        assert!(closes("no bugs").is_empty());
    }

    #[test]
    fn followup_tags_and_notes_the_delay() {
        let nmu = Nmu {
            signer: "m@x".into(),
            closes: vec![1145454],
            problems: vec![],
        };
        let lines = followup(&nmu, "libdeflate", "1.25-1.1", Delay::Days(2));
        assert_eq!(lines[0], "bts tag 1145454 + pending");
        assert_eq!(lines[1], "To: 1145454@bugs.debian.org");
        assert_eq!(
            lines[2],
            "Subject: libdeflate 1.25-1.1 uploaded to DELAYED/2"
        );
        assert!(lines[4].contains("DELAYED/2"));
        assert!(
            lines[4..].iter().all(|l| l.len() <= MAIL_WIDTH),
            "{lines:?}"
        );
        assert!(lines.len() > 5, "the note is wrapped: {lines:?}");

        let lines = followup(&nmu, "libdeflate", "1.25-1.1", Delay::None);
        assert_eq!(lines, ["bts tag 1145454 + pending"]);

        let none = Nmu {
            closes: vec![],
            ..nmu
        };
        assert!(followup(&none, "libdeflate", "1.25-1.1", Delay::Days(2)).is_empty());
    }
}
