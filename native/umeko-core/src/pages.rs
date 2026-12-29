//! Source view paging. Keep complete lines together, even when the next
//! line is too long to fit. Only subdivide lines that cannot fit by themselves.

pub fn index(
    text: &str,
    page_chars: usize,
    page_lines: usize,
    line_chars: usize,
    ends: &mut [u32],
) -> Option<usize> {
    if page_lines == 0 || line_chars == 0 || line_chars > page_chars {
        return None;
    }
    let mut count = 0;
    let mut push = |pos: usize| {
        *ends.get_mut(count)? = u32::try_from(pos).ok()?;
        count += 1;
        Some(())
    };
    let (mut pos, mut start, mut lines) = (0, 0, 0);
    for line in text.split_inclusive('\n') {
        // The line limit excludes the newline. The page limit includes it.
        let mut width = line.chars().count();
        let limit = page_chars.min(line_chars + usize::from(line.ends_with('\n')));
        if pos > start && (lines == page_lines || pos - start + width > page_chars || width > limit)
        {
            push(pos)?;
            start = pos;
            lines = 0;
        }
        while width > limit {
            pos += line_chars;
            push(pos)?;
            start = pos;
            width -= line_chars;
        }
        pos += width;
        lines += 1;
    }
    if pos > start {
        push(pos)?;
    }
    Some(count)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn counts_scalars_and_preserves_line_boundaries() {
        let mut ends = [0; 16];
        for (text, expected) in [
            ("", &[][..]),
            ("a\n中😀\n\nx", &[5, 7]),
            ("ab😀\nxy\n", &[4, 7]),
            ("a\n1234\nend", &[2, 5, 10]),
            ("123456\n", &[3, 7]),
            ("\n\n\n\n\n", &[2, 4, 5]),
        ] {
            let n = index(text, 6, 2, 3, &mut ends).unwrap();
            assert_eq!(&ends[..n], expected);
        }
        assert_eq!(index("abcdefg", 6, 2, 3, &mut ends[..1]), None);
        assert_eq!(index("x", 6, 2, 0, &mut ends), None);
    }
}
