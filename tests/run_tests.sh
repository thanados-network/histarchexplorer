#!/bin/bash

# Script to run tests in batches to avoid timeouts
# Usage: ./tests/run_tests.sh [quick|parallel|full|cov|batch]

MODE=${1:-quick}

case $MODE in
  quick)
    echo "Running quick tests (excluding slow)..."
    uv run pytest -m "not slow"
    ;;
  parallel)
    # Note: parallel execution may cause database conflicts in some tests.
    echo "Running quick tests in parallel..."
    uv run pytest -m "not slow" -n auto --dist loadfile
    ;;
  full)
    echo "Running all tests..."
    uv run pytest -m ""
    ;;
  cov)
    echo "Running all tests with coverage and HTML report..."
    uv run pytest -m "" --cov --cov-report=term --cov-report=html
    ;;
  batch)
    echo "Running tests in batches (file by file)..."
    for f in tests/test_*.py; do
      echo "Running $f..."
      uv run pytest "$f" || exit 1
    done
    ;;
  *)
    echo "Unknown mode: $MODE"
    echo "Usage: $0 [quick|parallel|full|cov|batch]"
    exit 1
    ;;
esac
