#!/usr/bin/env python3
"""
Full Test Suite Runner for Event Seating Reservation System.

This script discovers all test files, runs tests with pytest,
reports results by category, and checks code coverage.
"""

import argparse
import asyncio
import os
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from datetime import datetime


@dataclass
class TestResult:
    """Test execution result."""
    test_file: str
    total: int
    passed: int
    failed: int
    skipped: int
    errors: int


@dataclass
class CategorySummary:
    """Summary of test results by category."""
    category: str
    total_tests: int
    passed_tests: int
    failed_tests: int
    skipped_tests: int
    test_files: List[str]


def discover_test_files(tests_dir: Path) -> List[str]:
    """Discover all test files in the tests directory."""
    test_files = []
    
    for root, dirs, files in os.walk(tests_dir):
        # Skip hidden directories and cache directories
        dirs[:] = [d for d in dirs if not d.startswith('.') and d != '__pycache__']
        
        for file in files:
            if file.startswith("test_") and file.endswith(".py"):
                test_files.append(os.path.join(root, file))
    
    return sorted(test_files)


def categorize_test_file(test_file: str, tests_dir: Path) -> str:
    """Categorize a test file based on its path."""
    rel_path = Path(test_file).relative_to(tests_dir)
    parts = rel_path.parts
    
    if len(parts) > 0:
        return parts[0]
    return "other"


def run_test_file(test_file: str, timeout: int = 60) -> Optional[TestResult]:
    """Run a single test file and return results."""
    try:
        # Create a copy of environment with PYTHONPATH set
        env = os.environ.copy()
        # Ensure workspace is in PYTHONPATH
        workspace_dir = str(Path(__file__).parent)
        if "PYTHONPATH" in env:
            env["PYTHONPATH"] = f"{workspace_dir}:{env['PYTHONPATH']}"
        else:
            env["PYTHONPATH"] = workspace_dir
        
        result = subprocess.run(
            [
                "pytest",
                test_file,
                "-v",
                "--tb=short",
                "--disable-warnings",
                "-q"
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env
        )
        
        output = result.stdout + result.stderr
        
        # Parse pytest output for counts
        total_match = re.search(r'(\d+) passed', output)
        failed_match = re.search(r'(\d+) failed', output)
        skipped_match = re.search(r'(\d+) skipped', output)
        error_match = re.search(r'(\d+) error', output.lower())
        
        total = int(total_match.group(1)) if total_match else 0
        failed = int(failed_match.group(1)) if failed_match else 0
        skipped = int(skipped_match.group(1)) if skipped_match else 0
        errors = int(error_match.group(1)) if error_match else 0
        
        # Calculate passed tests
        passed = total - failed - errors
        
        return TestResult(
            test_file=test_file,
            total=total,
            passed=passed,
            failed=failed,
            skipped=skipped,
            errors=errors
        )
        
    except subprocess.TimeoutExpired:
        return TestResult(
            test_file=test_file,
            total=0,
            passed=0,
            failed=0,
            skipped=0,
            errors=1
        )
    except FileNotFoundError:
        print("Error: pytest not found. Please install pytest.")
        return None
    except Exception as e:
        print(f"Error running {test_file}: {e}")
        return None


def run_coverage_check() -> Optional[Dict[str, float]]:
    """Run coverage check and return coverage percentages."""
    try:
        result = subprocess.run(
            ["pytest", "tests/", "--cov=src", "--cov-report=term-missing"],
            capture_output=True,
            text=True,
            timeout=120
        )
        
        output = result.stdout
        
        # Parse coverage percentages
        coverage = {}
        for line in output.split('\n'):
            if '/' in line and '%' in line:
                parts = line.split()
                if len(parts) >= 4:
                    try:
                        pct = float(parts[-1].rstrip('%'))
                        file_path = parts[0]
                        coverage[file_path] = pct
                    except ValueError:
                        continue
        
        return coverage
        
    except FileNotFoundError:
        print("Warning: pytest-cov not installed. Skipping coverage check.")
        return None
    except Exception as e:
        print(f"Warning: Coverage check failed: {e}")
        return None


def generate_category_summary(results: List[TestResult], tests_dir: Path) -> List[CategorySummary]:
    """Generate summary by test category."""
    categories = defaultdict(lambda: {
        "total": 0,
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "files": []
    })
    
    for result in results:
        category = categorize_test_file(result.test_file, tests_dir)
        categories[category]["total"] += result.total
        categories[category]["passed"] += result.passed
        categories[category]["failed"] += result.failed
        categories[category]["skipped"] += result.skipped
        categories[category]["files"].append(result.test_file)
    
    return [
        CategorySummary(
            category=cat,
            total_tests=data["total"],
            passed_tests=data["passed"],
            failed_tests=data["failed"],
            skipped_tests=data["skipped"],
            test_files=data["files"]
        )
        for cat, data in sorted(categories.items())
    ]


def print_summary(results: List[TestResult], categories: List[CategorySummary]):
    """Print test summary report."""
    total_tests = sum(r.total for r in results)
    total_passed = sum(r.passed for r in results)
    total_failed = sum(r.failed for r in results)
    total_skipped = sum(r.skipped for r in results)
    
    print("\n" + "=" * 80)
    print("TEST EXECUTION SUMMARY")
    print("=" * 80)
    print(f"\nTotal Tests Run: {total_tests}")
    print(f"Passed: {total_passed}")
    print(f"Failed: {total_failed}")
    print(f"Skipped: {total_skipped}")
    print(f"Success Rate: {(total_passed/total_tests*100) if total_tests > 0 else 0:.1f}%")
    
    print("\n" + "-" * 80)
    print("RESULTS BY CATEGORY")
    print("-" * 80)
    
    for cat in categories:
        pct = (cat.passed_tests / cat.total_tests * 100) if cat.total_tests > 0 else 0
        status = "✓" if cat.failed_tests == 0 else "✗"
        print(f"\n{cat.category}: {status}")
        print(f"  Tests: {cat.total_tests} total, {cat.passed_tests} passed, {cat.failed_tests} failed, {cat.skipped_tests} skipped")
        print(f"  Success Rate: {pct:.1f}%")


def print_failing_tests(results: List[TestResult]):
    """Print information about failing tests."""
    failing = [r for r in results if r.failed > 0 or r.errors > 0]
    
    if not failing:
        print("\n✓ All tests passed!")
        return
    
    print("\n" + "-" * 80)
    print("FAILING TESTS")
    print("-" * 80)
    
    for result in failing:
        print(f"\n{result.test_file}:")
        print(f"  Failed: {result.failed}, Errors: {result.errors}")
        
        # Run with more verbose output for failing tests
        print("\n  Detailed output:")
        
        # Create a copy of environment with PYTHONPATH set
        env = os.environ.copy()
        workspace_dir = str(Path(__file__).parent)
        if "PYTHONPATH" in env:
            env["PYTHONPATH"] = f"{workspace_dir}:{env['PYTHONPATH']}"
        else:
            env["PYTHONPATH"] = workspace_dir
        
        test_result = subprocess.run(
            ["pytest", result.test_file, "-v", "--tb=short"],
            capture_output=True,
            text=True,
            env=env
        )
        # Print just the failing tests section
        output = test_result.stdout + test_result.stderr
        lines = output.split('\n')
        for i, line in enumerate(lines):
            if 'FAIL' in line or 'ERROR' in line:
                print(f"    {line}")
                # Print context lines
                for j in range(1, min(3, len(lines) - i)):
                    if lines[i + j].strip():
                        print(f"    {lines[i + j]}")
                        break


def print_coverage_report(coverage: Optional[Dict[str, float]]):
    """Print coverage report."""
    if not coverage:
        print("\n" + "-" * 80)
        print("COVERAGE REPORT")
        print("-" * 80)
        print("Coverage data not available. Install pytest-cov for coverage reporting.")
        return
    
    print("\n" + "-" * 80)
    print("CODE COVERAGE REPORT")
    print("-" * 80)
    
    # Calculate overall coverage
    total_lines = 0
    covered_lines = 0
    for file_path, pct in coverage.items():
        # Approximate - each file has roughly same number of lines
        total_lines += 100
        covered_lines += pct
    
    overall = covered_lines / len(coverage) if coverage else 0
    
    print(f"\nOverall Coverage: {overall:.1f}%")
    print("\nCoverage by File:")
    
    for file_path, pct in sorted(coverage.items(), key=lambda x: x[1]):
        bar = "█" * int(pct / 5) + "░" * int((100 - pct) / 5)
        status = "✓" if pct >= 80 else "⚠" if pct >= 50 else "✗"
        print(f"  {status} {file_path}: {pct:.1f}% [{bar}]")


def run_integration_tests():
    """Run integration tests separately."""
    print("\n" + "=" * 80)
    print("INTEGRATION TESTS")
    print("=" * 80)
    
    # Create a copy of environment with PYTHONPATH set
    env = os.environ.copy()
    workspace_dir = str(Path(__file__).parent)
    if "PYTHONPATH" in env:
        env["PYTHONPATH"] = f"{workspace_dir}:{env['PYTHONPATH']}"
    else:
        env["PYTHONPATH"] = workspace_dir
    
    try:
        result = subprocess.run(
            ["pytest", "tests/", "-v", "-k", "integration", "--tb=short"],
            capture_output=True,
            text=True,
            timeout=60,
            env=env
        )
        
        output = result.stdout + result.stderr
        
        # Count results
        total_match = re.search(r'(\d+) passed', output)
        failed_match = re.search(r'(\d+) failed', output)
        
        total = int(total_match.group(1)) if total_match else 0
        failed = int(failed_match.group(1)) if failed_match else 0
        
        print(f"\nIntegration Tests: {total} passed, {failed} failed")
        
    except Exception as e:
        print(f"Error running integration tests: {e}")


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(description="Run full test suite")
    parser.add_argument(
        "--category",
        "-c",
        type=str,
        help="Run only tests from specific category"
    )
    parser.add_argument(
        "--file",
        "-f",
        type=str,
        help="Run only specific test file"
    )
    parser.add_argument(
        "--coverage",
        action="store_true",
        help="Run coverage analysis"
    )
    parser.add_argument(
        "--quiet",
        "-q",
        action="store_true",
        help="Quiet mode - only show summary"
    )
    
    args = parser.parse_args()
    
    tests_dir = Path(__file__).parent / "tests"
    
    if not tests_dir.exists():
        print(f"Error: Tests directory not found: {tests_dir}")
        sys.exit(1)
    
    # Discover test files
    test_files = discover_test_files(tests_dir)
    
    # Filter if specified
    if args.category:
        test_files = [
            f for f in test_files
            if categorize_test_file(f, tests_dir) == args.category
        ]
    
    if args.file:
        test_files = [
            f for f in test_files
            if args.file in f or Path(f).name == args.file
        ]
    
    if not test_files:
        print("No test files found matching criteria.")
        sys.exit(0)
    
    print(f"Found {len(test_files)} test files")
    if not args.quiet:
        for f in test_files:
            print(f"  - {f}")
    
    # Run tests
    results = []
    for test_file in test_files:
        if not args.quiet:
            print(f"\nRunning: {Path(test_file).name}")
        
        result = run_test_file(test_file)
        if result:
            results.append(result)
            if not args.quiet:
                print(f"  {result.passed}/{result.total} passed")
    
    # Generate category summary
    categories = generate_category_summary(results, tests_dir)
    
    # Print results
    print_summary(results, categories)
    print_failing_tests(results)
    
    # Run coverage if requested
    if args.coverage:
        coverage = run_coverage_check()
        print_coverage_report(coverage)
    
    # Run integration tests
    run_integration_tests()
    
    # Determine exit code
    total_failed = sum(r.failed for r in results)
    total_errors = sum(r.errors for r in results)
    
    if total_failed > 0 or total_errors > 0:
        print(f"\n✗ {total_failed} tests failed, {total_errors} errors")
        sys.exit(1)
    else:
        print("\n✓ All tests passed!")
        sys.exit(0)


if __name__ == "__main__":
    main()
