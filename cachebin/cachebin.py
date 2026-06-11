import tarfile
import zipfile
from pathlib import Path
from platform import machine, system
from shutil import rmtree
from stat import S_IXGRP, S_IXOTH, S_IXUSR
from subprocess import PIPE, Popen
from typing import Callable, overload

import py7zr
import requests

SYSTEM_CACHE_DIR = {
    "linux": Path().home() / ".cache" / "cachebin",
    "darwin": Path().home() / "Library" / "Caches" / "cachebin",
    "windows": Path().home() / "AppData" / "Local" / "cachebin",
}


def download_file(url: str, directory_path: Path | str, force: bool = False) -> Path:
    """
    Downloads a file from the given URL and saves it to the specified directory.

    Args:
        url (str): The URL of the file to download.
        directory_path (Path): The directory where the file will be saved.

    Returns:
        Path of the downloaded file.
    """
    directory_path = Path(directory_path)  # Ensure directory_path is a Path object
    directory_path.mkdir(parents=True, exist_ok=True)
    filename = url.split("/")[-1]  # Extract the filename from the URL
    file_path = directory_path / filename

    if not file_path.exists() or force:
        response = requests.get(url, stream=True)
        response.raise_for_status()  # Raise an error for bad responses

        print(f"Downloading {url} to {file_path}...")
        with open(file_path, "wb") as file:
            for chunk in response.iter_content(chunk_size=8192):
                file.write(chunk)

    return file_path


def extract_archive(archive_path: Path | str, extract_path: Path | str) -> tuple[Path, bool]:  # noqa: PLR0912
    """
    Extracts a compressed archive to the specified directory.

    Args:
        archive_path (Path): The path to the archive file.
        extract_to (Path): The directory where the archive will be extracted.
    """
    archive_path = Path(archive_path)
    extract_path = Path(extract_path)
    if not archive_path.exists():
        raise FileNotFoundError(f"Archive {archive_path} does not exist.")

    extract_path.mkdir(parents=True, exist_ok=True)

    archive: zipfile.ZipFile | tarfile.TarFile | py7zr.SevenZipFile
    if archive_path.name.endswith(("tar.gz", "tgz")):
        archive = tarfile.open(archive_path, "r:gz")
    elif archive_path.name.endswith("tar.bz2"):
        archive = tarfile.open(archive_path, "r:bz2")
    elif archive_path.name.endswith("tar.xz"):
        archive = tarfile.open(archive_path, "r:xz")
    elif archive_path.name.endswith("tar"):
        archive = tarfile.open(archive_path, "r:")
    elif archive_path.name.endswith("zip"):
        archive = zipfile.ZipFile(archive_path, "r")
    elif archive_path.name.endswith("7z"):
        archive = py7zr.SevenZipFile(archive_path, "r")
    else:
        raise RuntimeError(f"Unsupported archive format: {archive_path}")

    extracted_parent_directory = extract_path

    top_item: zipfile.ZipInfo | tarfile.TarInfo | py7zr.FileInfo
    if isinstance(archive, zipfile.ZipFile):
        top_item = archive.infolist()[0]
        if top_item.is_dir():
            extracted_parent_directory = extract_path / top_item.filename

    elif isinstance(archive, tarfile.TarFile):
        top_item = archive.getmembers()[0]
        if top_item.isdir():
            extracted_parent_directory = extract_path / top_item.name

    elif isinstance(archive, py7zr.SevenZipFile):
        top_item = archive.list()[0]
        if top_item.is_directory:
            extracted_parent_directory = extract_path / top_item.filename

    extracted = False
    if not extracted_parent_directory.exists() or not any(extracted_parent_directory.iterdir()):
        print(f"Extracting {archive_path} to {extract_path}...")
        if isinstance(archive, tarfile.TarFile):
            archive.extractall(path=extract_path, filter="data")
        else:
            archive.extractall(path=extract_path)
        extracted = True
    return extracted_parent_directory, extracted


def make_executable(file_path: str | Path) -> None:
    file_path = Path(file_path)
    current_permissions = file_path.stat().st_mode
    # Add the executable bit for the owner, group, and others
    file_path.chmod(current_permissions | S_IXUSR | S_IXGRP | S_IXOTH)


def remove_directory(directory_path: str | Path) -> None:
    directory_path = Path(directory_path)
    if directory_path.exists():
        rmtree(directory_path)


class BinaryVersion:
    def __init__(self, version: str, parent: "BinaryManager"):
        self.parent = parent
        self.version = version
        self.url = self.parent.url_pattern.format(
            version=self.version,
            platform=self.parent._platform_string,
            extension=self.parent._extension,
            package_name=self.parent.package_name,
        )
        self.archive_name = self.url.split("/")[-1]
        self.archive_path = download_file(self.url, self.parent._archive_directory)
        self.extraction_directory_path = self.parent._package_directory / self.version
        extracted_path, extracted = extract_archive(self.archive_path, self.extraction_directory_path)
        self.binary_directory_path = extracted_path / self.parent._extracted_bin_path
        if not self.binary_directory_path.exists():
            raise FileNotFoundError(f"Binary directory path '{self.binary_directory_path}' does not exist.")
        if extracted:
            for command, args, acceptable_exit_codes in self.parent._post_extraction_calls:
                print(self.call(command, args, self.binary_directory_path, acceptable_exit_codes=acceptable_exit_codes))

    def get_binary_path(self, command: str | None = None) -> Path:
        """
        Returns the path to the binary for the specified command.

        Args:
            command (str): The command to get the binary path for.

        """
        if command is None:
            command = self.parent.package_name
        if self.parent._system == "windows":
            binary_path_exe = self.binary_directory_path / f"{command}.exe"
            binary_path_bat = self.binary_directory_path / f"{command}.bat"
            if binary_path_exe.exists():
                command = f"{command}.exe"
            elif binary_path_bat.exists():
                command = f"{command}.bat"
        binary_path = self.binary_directory_path / command
        if not binary_path.exists():
            raise FileNotFoundError(f"Binary '{binary_path}' does not exist.")
        return binary_path

    @overload
    def call(
        self,
        command: str | None = ...,
        arguments: list[str] | None = ...,
        working_directory: Path | str = ...,
        output_file_path: None = ...,
        acceptable_exit_codes: list[int] | None = ...,
    ) -> str: ...

    @overload
    def call(
        self,
        command: str | None = ...,
        arguments: list[str] | None = ...,
        working_directory: Path | str = ...,
        output_file_path: str | Path = ...,
        acceptable_exit_codes: list[int] | None = ...,
    ) -> None: ...

    def call(
        self,
        command: str | None = None,
        arguments: list[str] | None = None,
        working_directory: Path | str = Path.cwd(),
        output_file_path: str | Path | None = None,
        acceptable_exit_codes: list[int] | None = None,
    ) -> str | None:
        """
        Calls the binary with the specified command and arguments.

        Args:
            command (str): The command to execute.
            *args (str): Additional arguments for the command.

        Returns:
            str: The output of the command.
        """
        working_directory = Path(working_directory)
        if command is None:
            command = self.parent.package_name
        binary_path = self.get_binary_path(command)

        make_executable(binary_path)

        creation_flag = (
            0x08000000 if self.parent._system == "windows" else 0
        )  # set creation flag to not open in new console on windows

        if arguments is None:
            arguments = []

        if output_file_path is not None:
            output_file_path = Path(output_file_path)
            if not output_file_path.is_absolute():
                output_file_path = working_directory / output_file_path
            output_stream = open(output_file_path, "w")
        process = Popen(
            [str(binary_path)] + arguments,
            stdout=PIPE if output_file_path is None else output_stream,
            stderr=PIPE,
            creationflags=creation_flag,
            cwd=working_directory,
        )
        stdout, stderr = process.communicate()
        if acceptable_exit_codes is None:
            acceptable_exit_codes = [0]
        if process.returncode not in acceptable_exit_codes:
            raise RuntimeError(
                f"Command '{binary_path} {' '.join(arguments)}' failed with error:\n"
                f"{stderr.decode('utf-8')}\n{stdout.decode('utf-8')}"
            )
        if output_file_path is None:
            return stdout.decode("utf-8")
        output_stream.close()
        return None

    def clear_cache(self) -> None:
        """
        Clears the cache for the version.
        """
        remove_directory(self.extraction_directory_path)
        self.archive_path.unlink(missing_ok=True)


def default_platform_string(system: str, architecture: str) -> str:
    return f"{system}-{architecture}"


def default_extracted_bin_path(system: str, architecture: str) -> str:
    return "bin"


class BinaryManager:
    def __init__(  # noqa: PLR0913
        self,
        package_name: str,
        url_pattern: str,
        get_archive_extension: Callable[[str], str],  # returns archive extension based on system
        get_platform_string: Callable[
            [str, str], str
        ] = default_platform_string,  # returns platform string used in url_pattern
        get_extracted_bin_path: Callable[[str, str], str] = default_extracted_bin_path,  # returns extracted bin path
        cache_directory: Path | str | None = None,
        post_extraction_calls: list[tuple[str, list[str], list[int]]] | None = None,
    ):
        self.package_name = package_name
        self.url_pattern = url_pattern
        self._system = system().lower()
        self._architecture = machine().lower()
        self._platform_string = get_platform_string(self._system, self._architecture)
        self._extension = get_archive_extension(self._system)
        self._extracted_bin_path = get_extracted_bin_path(self._system, self._architecture)
        self._post_extraction_calls: list[tuple[str, list[str], list[int]]]
        if post_extraction_calls is None:
            self._post_extraction_calls = []
        else:
            self._post_extraction_calls = post_extraction_calls

        self._cache_directory: Path
        if cache_directory is None:
            cache_directory = SYSTEM_CACHE_DIR.get(self._system)
            if cache_directory is None:
                raise ValueError(f"Unsupported system: {self._system}")
            self._cache_directory = cache_directory
        else:
            self._cache_directory = Path(cache_directory)
        self._downloads_directory = self._cache_directory / "downloads"
        self._archive_directory = self._downloads_directory / self.package_name
        self._packages_directory = self._cache_directory / "packages"
        self._package_directory = self._packages_directory / self.package_name
        self._versions: dict[str, BinaryVersion] = {}

    def get_version(self, version: str) -> BinaryVersion:
        """
        Adds a version to the manager.

        Args:
            version (str): The version to add.

        Returns:
            BinaryVersion object for the added version.
        """
        if version not in self._versions:
            self._versions[version] = BinaryVersion(version, self)
        return self._versions[version]

    def add_post_extraction_call(
        self, command: str, args: list[str], acceptable_exit_codes: list[int] | None = None
    ) -> None:
        """
        Adds a post-extraction call to the manager.

        Args:
            command (str): The command to execute.
            args (list[str]): Additional arguments for the command.
            acceptable_exit_codes (list[int] | None): Exit codes to treat as success. Defaults to [0].
        """
        if acceptable_exit_codes is None:
            acceptable_exit_codes = [0]
        self._post_extraction_calls.append((command, args, acceptable_exit_codes))

    def clear_cache(self) -> None:
        """
        Clears the cache for the package manager.
        """
        remove_directory(self._archive_directory)
        remove_directory(self._package_directory)
