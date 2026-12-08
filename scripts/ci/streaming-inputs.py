"""Fetch the verified NVIDIA release inputs and streaming build tools."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import urllib.request
import zipfile

WORK = Path('C:/streaming')
UPSTREAM = 'Likely7/Veyra-NRVideo'
VERSION = '2.2.5'
DONOR = f'Veyra-{VERSION}-NVIDIA-win64-portable.zip'
RELEASES = [
    (UPSTREAM, 'v'+VERSION, DONOR,
     '33570e6958582fc73304f470ec5e0d1b88c1d7225cb042a5ee521b286eca5e4e'),
    (UPSTREAM, 'v2.2.5-sources', 'FFmpeg-9.0.2-Veyra-patched-source.zip',
     'e5d28cdf201a287964e146cf68a36ce1576ba3fa68bfd506ee633fa00305c268'),
    (UPSTREAM, 'v2.2.5-sources', 'Veyra-2.2.1-remoteplay-dovi-source.zip',
     'badadf44952d13b316a03d7ca20e2a8d200a4449346bf06b0e11802a48ca80d4'),
    (UPSTREAM, 'v2.2.5-sources', 'Veyra-2.2.2-rdna3-network-source.zip',
     '20a21b3eacba798bb60a057f78238ab20ef4f14c229507dda9436d5dce80815a'),
    ('protocolbuffers/protobuf', 'v33.4', 'protoc-33.4-win64.zip',
     '0b31be019b9fe45a388e93bf1f16d70afdf9ce5caf958ea47892fbc868b5a1b3'),
]
RIFE = ('liusihang/Veyra-RadioSub', 'v2.2.3-RadioSub', 'Veyra-2.2.3-RadioSub-NVIDIA-Windows-x64.zip',
        '9207c75f4c900eabcebb08176627654c67d64d1838cbda7e9c0b33bd6fd74a8f')


def verify(path, expected):
    with path.open('rb') as stream:
        actual = hashlib.file_digest(stream, 'sha256').hexdigest()
    if actual != expected:
        raise ValueError(f'{path.name}: got {actual}, expected {expected}')


def fetch_release(repo, tag, name, expected):
    print('Fetch pinned release asset:', name, flush=True)
    path = WORK / name
    if not path.exists():
        subprocess.run(['gh', 'release', 'download', tag, '-R', repo, '-p', name, '-D', str(WORK)],
                       check=True, timeout=600)
    verify(path, expected)
    return dict(name=name, sha256=expected, url=f'https://github.com/{repo}/releases/download/{tag}/{name}')


def stage_sdks():
    with zipfile.ZipFile(WORK / 'protoc-33.4-win64.zip') as archive:
        archive.extractall(WORK / 'protoc')
    for key, package, version, expected in [
        ('ort', 'microsoft.ml.onnxruntime.directml', '1.24.4',
         '57e9f11b73437bef7a309496135d4c1f96b1a8e9ddba60013fa27bfc1d788681'),
        ('dml', 'microsoft.ai.directml', '1.15.4',
         '4e7cb7ddce8cf837a7a75dc029209b520ca0101470fcdf275c1f49736a3615b9'),
    ]:
        path = WORK / (key + '.nupkg')
        url = f'https://api.nuget.org/v3-flatcontainer/{package}/{version}/{package}.{version}.nupkg'
        urllib.request.urlretrieve(url, path)
        verify(path, expected)
        with zipfile.ZipFile(path) as archive:
            prefix = 'build/native/include/' if key == 'ort' else 'include/'
            for member in archive.namelist():
                if member.startswith(prefix):
                    archive.extract(member, WORK / 'ort-sdk' / key)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rife', action='store_true', help='Fetch the alternate RIFE runtime donor only')
    args = parser.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    if args.rife:
        record = fetch_release(*RIFE)
        (WORK / 'rife-input.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
    else:
        records = [fetch_release(*asset) for asset in RELEASES]
        (WORK / 'release-inputs.json').write_text(json.dumps(records, indent=2), encoding='utf-8')
        stage_sdks()


if __name__ == '__main__':
    main()
