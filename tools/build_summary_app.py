#!/usr/bin/env python3
"""
Build script for the Summary Chapter React application.

Production builds stay in the React checkout's dist/ directory by default.
Use a separate checkout to update the served summary page and its assets.

Usage:
    python tools/build_summary_app.py --mode [development|production]
    python tools/build_summary_app.py --source-dir /path/to/summary-app --output-dir app/static/summary-chapter
    python tools/build_summary_app.py --mode production --skip-install
    python tools/build_summary_app.py --mode production --node-path /path/to/node --npm-path /path/to/npm

Options:
    --mode              Build mode: 'development' or 'production' (default: production)
    --source-dir        React checkout with package.json (default: app/static/summary-chapter)
    --output-dir        Optionally copy the production build outside the checkout
    --skip-install      Skip npm dependency installation
    --verbose           Enable verbose output
    --node-path         Specify the path to the Node.js executable (useful if auto-detection fails)
    --npm-path          Specify the path to the npm executable (useful if auto-detection fails)
"""

import argparse
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler()],
)
logger = logging.getLogger("build_summary_app")

SUMMARY_DIR = Path(__file__).resolve().parents[1] / "app/static/summary-chapter"


def check_node_npm():
    """Check if Node.js and npm are installed."""
    # Try multiple possible locations for Node.js and npm
    possible_node_paths = [
        "node",  # Standard PATH resolution
        "C:\\Program Files\\nodejs\\node.exe",  # Common Windows location
        os.path.expandvars("%APPDATA%\\npm\\node.exe"),  # npm global install location
        os.path.expanduser(
            "~\\AppData\\Roaming\\nvm\\current\\node.exe"
        ),  # NVM location
        os.path.expanduser(
            "~\\AppData\\Roaming\\nvm\\v22.13.1\\node.exe"
        ),  # Specific NVM version
        os.path.expanduser(
            "~\\AppData\\Roaming\\nvm\\latest\\node.exe"
        ),  # Latest NVM version
        "C:\\Program Files\\nodejs\\node.exe",  # Standard install location
        "C:\\nodejs\\node.exe",  # Alternative install location
    ]

    possible_npm_paths = [
        "npm",  # Standard PATH resolution
        "C:\\Program Files\\nodejs\\npm.cmd",  # Common Windows location
        os.path.expandvars("%APPDATA%\\npm\\npm.cmd"),  # npm global install location
        os.path.expanduser(
            "~\\AppData\\Roaming\\nvm\\current\\npm.cmd"
        ),  # NVM location
        os.path.expanduser(
            "~\\AppData\\Roaming\\nvm\\v22.13.1\\npm.cmd"
        ),  # Specific NVM version
        os.path.expanduser(
            "~\\AppData\\Roaming\\nvm\\latest\\npm.cmd"
        ),  # Latest NVM version
        "C:\\Program Files\\nodejs\\npm.cmd",  # Standard install location
        "C:\\nodejs\\npm.cmd",  # Alternative install location
    ]

    # Try to find node executable
    node_path = None
    for path in possible_node_paths:
        try:
            result = subprocess.run(
                [path, "--version"], capture_output=True, text=True, check=True
            )
            node_path = path
            logger.info(f"Found Node.js at {path}: {result.stdout.strip()}")
            break
        except (subprocess.SubprocessError, FileNotFoundError) as e:
            logger.debug(f"Node.js not found at {path}: {str(e)}")

    # Try to find npm executable
    npm_path = None
    for path in possible_npm_paths:
        try:
            result = subprocess.run(
                [path, "--version"], capture_output=True, text=True, check=True
            )
            npm_path = path
            logger.info(f"Found npm at {path}: {result.stdout.strip()}")
            break
        except (subprocess.SubprocessError, FileNotFoundError) as e:
            logger.debug(f"npm not found at {path}: {str(e)}")

    if node_path and npm_path:
        return True, node_path, npm_path

    # Print diagnostic information
    logger.error("Node.js or npm not found. Please install them and try again.")
    logger.error("PATH environment variable: " + os.environ.get("PATH", "Not found"))
    logger.error("Current working directory: " + os.getcwd())

    # Additional diagnostics
    logger.error("\nDiagnostic information:")
    logger.error("Checked the following Node.js paths:")
    for path in possible_node_paths:
        logger.error(f"  - {path}")
    logger.error("Checked the following npm paths:")
    for path in possible_npm_paths:
        logger.error(f"  - {path}")

    # Suggest solutions
    logger.error("\nPossible solutions:")
    logger.error("1. Ensure Node.js and npm are installed and in your PATH")
    logger.error("2. Try running the script with the full path to Node.js/npm")
    logger.error("3. Try running the script outside of a virtual environment")
    logger.error("4. Check if your Node.js installation is corrupted")

    return False, None, None


def install_dependencies(app_dir, npm_path="npm", verbose=False):
    """Install npm dependencies."""
    logger.info("Installing npm dependencies...")

    npm_cmd = [npm_path, "install"]
    if not verbose:
        npm_cmd.append("--quiet")

    try:
        subprocess.run(npm_cmd, cwd=app_dir, check=True)
        logger.info("Dependencies installed successfully.")
        return True
    except subprocess.SubprocessError as e:
        logger.error(f"Failed to install dependencies: {e}")
        return False


def build_app(app_dir, mode="production", npm_path="npm", verbose=False):
    """Build the React app."""
    logger.info(f"Building React app in {mode} mode...")

    # Determine the build command based on mode
    if mode == "production":
        build_cmd = [npm_path, "run", "build"]
    else:  # development
        build_cmd = [npm_path, "run", "build:dev"]

    if not verbose:
        build_cmd.append("--quiet")

    try:
        subprocess.run(build_cmd, cwd=app_dir, check=True)
        logger.info(f"React app built successfully in {mode} mode.")
        return True
    except subprocess.SubprocessError as e:
        logger.error(f"Failed to build React app: {e}")
        return False


def _contains(parent: Path, child: Path) -> bool:
    """Compare directory identities too, since resolve() can preserve case aliases."""
    if child.is_relative_to(parent):
        return True
    return parent.exists() and any(
        path.exists() and path.samefile(parent) for path in (child, *child.parents)
    )


def _build_paths(app_dir, output_dir):
    """Keep npm's dist and any explicit copy destination in separate trees."""
    source = Path(app_dir).resolve()
    if (source / "dist").is_symlink():
        raise ValueError(f"Refusing to build through a dist symlink in {source}")
    if output_dir is None:
        return source, None

    if Path(output_dir).is_symlink():
        raise ValueError(f"Refusing to copy into a symlink: {output_dir}")
    destination = Path(output_dir).resolve()
    if _contains(source, destination) or _contains(destination, source):
        raise ValueError(
            f"Output {destination} overlaps the React checkout {source}. "
            "Omit --output-dir to keep the build in dist/."
        )
    return source, destination


def _served_page(staged: Path, destination: Path) -> str:
    """Keep the served page's script order and indexing policy across builds."""
    shell = (destination / "index.html").read_text(encoding="utf-8")
    generated = (staged / "index.html").read_text(encoding="utf-8")
    for script in ("summary-state-handler.js", "react-app-patch.js"):
        if not (destination / script).is_file() or script not in shell:
            raise ValueError(f"Missing summary runtime script or reference: {script}")

    # The checked-in page loads one module and one stylesheet from this mount.
    for attribute, extension in (("src", "js"), ("href", "css")):
        pattern = rf"""{attribute}=["']/adventure/assets/([\w.-]+\.{extension})["']"""
        old = re.findall(pattern, shell)
        new = re.findall(pattern, generated)
        if len(old) != 1 or len(new) != 1 or not (staged / "assets" / new[0]).is_file():
            raise ValueError(
                f"Expected one .{extension} entry under /adventure/assets/"
            )
        shell = shell.replace(
            f"/adventure/assets/{old[0]}", f"/adventure/assets/{new[0]}"
        )
    return shell


def _publish_build(dist: Path, destination: Path) -> None:
    """Stage files before replacing individual assets, with index.html last."""
    if not (dist / "index.html").is_file():
        raise ValueError(f"Missing build output: {dist / 'index.html'}")

    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination) as temp:
        staged = Path(temp) / "dist"
        shutil.copytree(dist, staged, symlinks=True, copy_function=shutil.copy2)
        files = []
        served = SUMMARY_DIR.exists() and destination.samefile(SUMMARY_DIR)
        for path in staged.rglob("*"):
            relative = path.relative_to(staged)
            if path.is_symlink() or (destination / relative).is_symlink():
                raise ValueError(f"Refusing to copy through a symlink: {relative}")
            if not path.is_file() or relative == Path("index.html"):
                continue
            if not served or relative.parts[0] == "assets":
                files.append(relative)

        index = staged / "index.html"
        if served:
            index.write_text(_served_page(staged, destination), encoding="utf-8")
        for relative in files:
            target = destination / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            (staged / relative).replace(target)
        index.replace(destination / "index.html")


def copy_build_output(app_dir, output_dir, max_retries=3):
    """Copy a completed build without clearing the destination or the checkout."""
    for attempt in range(max_retries):
        try:
            source, destination = _build_paths(app_dir, output_dir)
            _publish_build(source / "dist", destination)
            logger.info(f"Build output copied to {destination}")
            return True
        except PermissionError as exc:
            logger.error(f"Permission error copying build output: {exc}")
            if attempt + 1 < max_retries:
                time.sleep(2 ** (attempt + 1))
        except (OSError, ValueError, RuntimeError) as exc:
            logger.error(f"Failed to copy build output: {exc}")
            return False
    return False


def start_dev_server(app_dir, npm_path="npm", verbose=False):
    """Start the development server."""
    logger.info("Starting development server...")

    dev_cmd = [npm_path, "run", "dev"]
    if not verbose:
        dev_cmd.append("--quiet")

    try:
        # Run the development server (this will block until terminated)
        subprocess.run(dev_cmd, cwd=app_dir, check=True)
    except KeyboardInterrupt:
        logger.info("Development server stopped.")
    except subprocess.SubprocessError as e:
        logger.error(f"Failed to start development server: {e}")
        return False

    return True


def main():
    """Main function."""
    parser = argparse.ArgumentParser(description="Build the Summary Chapter React app.")
    parser.add_argument(
        "--mode",
        choices=["development", "production"],
        default="production",
        help="Build mode: 'development' or 'production' (default: production)",
    )
    parser.add_argument(
        "--source-dir",
        default=SUMMARY_DIR,
        help=f"React checkout containing package.json (default: {SUMMARY_DIR})",
    )
    parser.add_argument(
        "--output-dir",
        help="Copy the production build to a separate directory (default: leave in dist/)",
    )
    parser.add_argument(
        "--skip-install",
        action="store_true",
        help="Skip npm dependency installation",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable verbose output",
    )
    parser.add_argument(
        "--node-path",
        help="Specify the path to the Node.js executable",
    )
    parser.add_argument(
        "--npm-path",
        help="Specify the path to the npm executable",
    )

    args = parser.parse_args()

    # Set logging level based on verbose flag
    if args.verbose:
        logger.setLevel(logging.DEBUG)

    try:
        app_dir, output_dir = _build_paths(args.source_dir, args.output_dir)
    except (OSError, ValueError, RuntimeError) as exc:
        logger.error(f"Invalid build paths: {exc}")
        return 1
    if not (app_dir / "package.json").is_file():
        logger.error(
            f"Missing package.json in {app_dir}. Set --source-dir to the React checkout."
        )
        return 1

    logger.info(f"React app directory: {app_dir}")
    logger.info(f"Build mode: {args.mode}")

    # Use command-line specified paths if provided
    if args.node_path and args.npm_path:
        logger.info(f"Using specified Node.js path: {args.node_path}")
        logger.info(f"Using specified npm path: {args.npm_path}")
        node_path = args.node_path
        npm_path = args.npm_path

        # Verify the specified paths work
        try:
            node_version = subprocess.run(
                [node_path, "--version"], capture_output=True, text=True, check=True
            )
            npm_version = subprocess.run(
                [npm_path, "--version"], capture_output=True, text=True, check=True
            )
            logger.info(f"Node.js version: {node_version.stdout.strip()}")
            logger.info(f"npm version: {npm_version.stdout.strip()}")
        except (subprocess.SubprocessError, FileNotFoundError) as e:
            logger.error(f"Error using specified paths: {e}")
            logger.error("Please check the paths and try again.")
            return 1
    else:
        # Auto-detect Node.js and npm
        node_npm_check, node_path, npm_path = check_node_npm()
        if not node_npm_check:
            logger.error(
                "You can specify paths with --node-path and --npm-path options."
            )
            return 1

    # Install dependencies if not skipped
    if not args.skip_install:
        if not install_dependencies(app_dir, npm_path, args.verbose):
            return 1
    else:
        logger.info("Skipping dependency installation.")

    # Handle development mode
    if args.mode == "development":
        logger.info("Starting development server...")
        return 0 if start_dev_server(app_dir, npm_path, args.verbose) else 1

    # Handle production mode
    if not build_app(app_dir, args.mode, npm_path, args.verbose):
        return 1

    dist = app_dir / "dist"
    if dist.is_symlink() or not (dist / "index.html").is_file():
        logger.error(f"Expected a build in {dist} with an index.html file.")
        return 1
    if output_dir is not None and not copy_build_output(app_dir, output_dir):
        return 1

    logger.info(f"Summary Chapter React app built successfully in {args.mode} mode.")
    logger.info(f"The app is available at: {output_dir or dist}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
