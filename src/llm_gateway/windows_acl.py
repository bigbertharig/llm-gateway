"""Native Windows owner-only permissions for Gateway cloud credential storage."""

import stat
from pathlib import Path

import ntsecuritycon
import pywintypes
import win32api
import win32con
import win32file
import win32security


def _user_sid():
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        return win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    finally:
        token.Close()


def require_private_acl(path: Path) -> None:
    if path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise PermissionError(f"Credential storage cannot use a reparse point: {path}")
    try:
        descriptor = win32security.GetNamedSecurityInfo(
            str(path), win32security.SE_FILE_OBJECT,
            win32security.OWNER_SECURITY_INFORMATION | win32security.DACL_SECURITY_INFORMATION,
        )
        sid = _user_sid()
        acl = descriptor.GetSecurityDescriptorDacl()
        if (descriptor.GetSecurityDescriptorOwner() != sid or acl is None or acl.GetAceCount() == 0
                or any(ace[0][0] != win32security.ACCESS_ALLOWED_ACE_TYPE or ace[2] != sid
                       for ace in (acl.GetAce(index) for index in range(acl.GetAceCount())))):
            raise PermissionError(f"Credential storage must grant access only to its owner: {path}")
    except pywintypes.error as exc:
        raise PermissionError(f"Cannot verify Windows access permissions: {path}") from exc


def create_private_directory(path: Path) -> None:
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        sid = _user_sid()
        acl = win32security.ACL()
        acl.AddAccessAllowedAceEx(
            win32security.ACL_REVISION,
            win32con.OBJECT_INHERIT_ACE | win32con.CONTAINER_INHERIT_ACE,
            ntsecuritycon.FILE_ALL_ACCESS, sid,
        )
        attributes = pywintypes.SECURITY_ATTRIBUTES()
        descriptor = attributes.SECURITY_DESCRIPTOR
        descriptor.SetSecurityDescriptorDacl(True, acl, False)
        descriptor.SetSecurityDescriptorControl(
            win32security.SE_DACL_PROTECTED, win32security.SE_DACL_PROTECTED
        )
        try:
            win32file.CreateDirectory(str(path), attributes)
        except pywintypes.error as exc:
            if exc.winerror != 183:
                raise OSError(f"Cannot create private credential directory: {path}") from exc
    require_private_acl(path)
