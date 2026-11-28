# Python Unittest Adapter

Zero-dependency adapter for Python repositories (dogfooded on `ravisvi/tinyteam` itself).

## `.tinyteam.yml` Snippet
```yaml
adapter: python-unittest
commands:
  build: python3 -m py_compile scripts/*.py
  test: python3 -m unittest discover -s tests -v
  junit_dir: build/test-results
```
