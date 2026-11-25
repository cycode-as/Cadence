"""Fix encoding issues across all templates and fixtures."""
import sys
from pathlib import Path

FRONTEND_DIR = Path(__file__).parent.parent
TEMPLATES_DIR = FRONTEND_DIR / "templates"
FIXTURES_DIR = FRONTEND_DIR / "fixtures" / "mock_context"

# Mojibake replacements
FIXES = {
    'â€"': '—',  # en dash
    'â€™': "'",  # apostrophe
    'Â·': '·',   # middle dot
    'Ã—': '×',   # multiplication sign
    'Ã‚Â·': '·',
    'Ã‚': '',
    'â€': '',
}

def fix_file(path: Path):
    """Fix encoding in a single file."""
    try:
        content = path.read_text(encoding='utf-8')
        original = content
        
        for bad, good in FIXES.items():
            content = content.replace(bad, good)
        
        if content != original:
            path.write_text(content, encoding='utf-8')
            return True
    except Exception as e:
        print(f"Error fixing {path}: {e}")
    return False

def main():
    fixed = 0
    
    # Fix templates
    for tmpl in TEMPLATES_DIR.rglob("*.html"):
        if fix_file(tmpl):
            print(f"Fixed: {tmpl.relative_to(FRONTEND_DIR)}")
            fixed += 1
    
    # Fix fixtures
    for fix in FIXTURES_DIR.rglob("*.json"):
        if fix_file(fix):
            print(f"Fixed: {fix.relative_to(FRONTEND_DIR)}")
            fixed += 1
    
    print(f"\nTotal files fixed: {fixed}")

if __name__ == "__main__":
    main()
