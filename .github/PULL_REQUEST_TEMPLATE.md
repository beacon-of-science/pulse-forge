## Summary

<!-- Briefly describe what changed and why. -->

## Verification

- [ ] `python3 -B -X utf8 -m unittest discover -s tests -v`
- [ ] Other checks (if applicable):

## Checklist

- [ ] Works across Windows / macOS / Linux (or platform-specific scope is clearly noted)
- [ ] No third-party Python dependencies added
- [ ] No hardcoded personal paths, credentials, or model version names
- [ ] Preserves `seal_oracle.py` integrity checks and default sandbox behavior
