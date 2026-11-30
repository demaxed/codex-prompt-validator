"""Record the architect configuration actually present at preparation or judgment."""

import hashlib
import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
SKILLS = {
    'prepare': ('task-refinement', 'task-audit', 'task-feedback'),
    'judge': ('task-judge', 'task-feedback'),
}


def git_output(root, *arguments):
    try:
        result = subprocess.run(
            ['git', '--no-optional-locks', '-C', str(root), *arguments],
            capture_output=True, text=True, timeout=5, check=False,
        )
        return result.stdout.strip() if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def capture_config(stage, model=None, reasoning_effort=None, *, root=ROOT):
    """Hash configuration content only. Unavailable files and Git facts stay unknown."""
    skills = {name: f'.agents/skills/{name}/SKILL.md' for name in SKILLS[stage]}
    template = 'templates/implementation-task.md'
    rubric = 'references/judge-rubric.md'
    paths = ['AGENTS.md', '.codex/config.toml', template, *skills.values()]
    if stage == 'judge':
        paths.extend([rubric, 'references/judge-storage.md'])
    else:
        paths.extend(['references/task-storage.md', 'references/specification-completeness.md',
                      'references/context-engineering.md', 'references/development-workflows.md'])
    hashes = {}
    for name in paths:
        try:
            hashes[name] = hashlib.sha256((root / name).read_bytes()).hexdigest()
        except OSError:
            hashes[name] = None
    status = git_output(root, 'status', '--porcelain', '--untracked-files=all', '--', *paths)
    fingerprint = json.dumps(hashes, sort_keys=True, separators=(',', ':')).encode()
    return {
        'commit_sha': git_output(root, 'rev-parse', '--verify', 'HEAD'),
        'instructions_dirty': None if status is None else bool(status),
        'configuration_sha256': hashlib.sha256(fingerprint).hexdigest(),
        'file_hashes': hashes,
        'skill_hashes': {name: hashes[path] for name, path in skills.items()},
        'prompt_template_version': hashes[template],
        'model': model, 'reasoning_effort': reasoning_effort,
    }
