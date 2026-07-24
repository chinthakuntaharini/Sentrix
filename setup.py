"""
VeeSee Setup Script
"""

from setuptools import setup, find_packages
import os

# Read README file
def read_readme():
    with open("README.md", "r", encoding="utf-8") as fh:
        return fh.read()

# Read requirements
def read_requirements():
    with open("requirements.txt", "r", encoding="utf-8") as fh:
        return [line.strip() for line in fh if line.strip() and not line.startswith("#")]

setup(
    name="veesee",
    version="1.0.0",
    author="VeeSee Development Team",
    author_email="dev@veesee.ai",
    description="AI-Powered Real-Time Vehicle Identification & Surveillance System",
    long_description=read_readme(),
    long_description_content_type="text/markdown",
    url="https://github.com/veesee/veesee",
    packages=find_packages(),
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Developers",
        "Intended Audience :: System Administrators",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.8",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Topic :: Scientific/Engineering :: Artificial Intelligence",
        "Topic :: Security",
        "Topic :: Multimedia :: Video :: Capture",
        "Topic :: Software Development :: Libraries :: Python Modules",
    ],
    python_requires=">=3.8",
    install_requires=read_requirements(),
    extras_require={
        "dev": [
            "pytest>=6.0",
            "pytest-cov>=2.0",
            "black>=21.0",
            "flake8>=3.9",
            "isort>=5.0",
        ],
        "gpu": [
            "torch>=1.9.0+cu111",
            "torchvision>=0.10.0+cu111",
        ],
        "cloud": [
            "boto3>=1.20.0",
            "pymongo[srv]>=4.0",
        ],
    },
    entry_points={
        "console_scripts": [
            "veesee=app:main",
            "veesee-test=run_tests:main",
        ],
    },
    include_package_data=True,
    package_data={
        "": ["*.html", "*.css", "*.js", "*.json", "*.md", "*.txt", "*.yml", "*.yaml"],
        "dashboard": ["templates/*", "static/css/*", "static/js/*"],
    },
    project_urls={
        "Bug Reports": "https://github.com/veesee/veesee/issues",
        "Source": "https://github.com/veesee/veesee",
        "Documentation": "https://veesee.readthedocs.io/",
    },
)