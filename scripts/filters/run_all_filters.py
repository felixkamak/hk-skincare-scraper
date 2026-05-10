import os
import subprocess
import sys


SCRIPTS = [
    "filter_instagram.py",
    "filter_reddit.py",
    "filter_youtube.py",
    "filter_babykingdom.py",
    "filter_lihkg.py",
    "filter_yestyle.py",
    "filter_hktvmall.py",
]


def main():
    script_dir = os.path.dirname(os.path.abspath(__file__))

    for script_name in SCRIPTS:
        print(f"=== Running {script_name} ===")
        subprocess.run([sys.executable, os.path.join(script_dir, script_name)], check=True)

    print("=== All filters complete ===")


if __name__ == "__main__":
    main()
