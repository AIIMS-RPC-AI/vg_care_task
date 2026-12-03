#!/usr/bin/env python

"""The setup script."""

from pathlib import Path

from setuptools import find_packages, setup

readme = Path("README.md").read_text()

requirements = [
    "django",
    "djangorestframework",
    "pydantic",
]

setup(
    author="Open Healthcare Network",
    author_email="info@ohc.network",
    python_requires=">=3.13",
    classifiers=[
        "Development Status :: 2 - Pre-Alpha",
        "Intended Audience :: Developers",
        "License :: OSI Approved :: MIT License",
        "Natural Language :: English",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.13",
    ],
    description="Follow-up tasks with a due date, raised from clinical notes",
    install_requires=requirements,
    license="MIT license",
    long_description=readme,
    long_description_content_type="text/markdown",
    include_package_data=True,
    keywords="vg_care_task",
    name="vg_care_task",
    packages=find_packages(include=["vg_care_task", "vg_care_task.*"]),
    url="https://github.com/ohcnetwork/vg_care_task",
    version="0.1.0",
    zip_safe=False,
)
