"""Trusted policy source for the *bounded* synthetic fixture only.
The private fixture owner supplies IDs. No product code or arbitrary volume discovery.
"""
import os
import stat
from broker import check, Probe


def stamp(path, want_dir, volume):
    st = path.stat(follow_symlinks=False)
    check(st.st_dev==volume and st.st_ino and not st.st_file_attributes & 0x400)
    check(stat.S_ISDIR(st.st_mode) if want_dir else stat.S_ISREG(st.st_mode))
    return st.st_ino


class FixtureOwner:
    # Complete list of candidate profile sites in this test, fixed by the fixture creator.
    # In particular, the owner never walks the whole selected disk on a query.
    sites = ('policy','open','phase')

    def __init__(self):
        self.epoch = 0

    def capture(self, root, volume):
        profile_ids = []
        denied = set()
        for site in self.sites:
            path = root/site
            key = stamp(path,True,volume)
            marks = []
            for name in ('core.sqlite','instance.json','settings.json','system.sqlite'):
                try:
                    identity = stamp(path/name,False,volume)
                except FileNotFoundError:
                    continue
                marks.append((name,identity))
            protected = site=='policy' or (len(marks)>=2 and marks[0][0]=='core.sqlite')
            profile_ids.append((site,key,tuple(marks)))
            if protected:
                denied.add(key)
                # Test profiles are flat. Unknown shape, reparse or overflow => no response.
                with os.scandir(path) as entries:
                    for entry in entries:
                        denied.add(stamp(path/entry.name,False,volume))
                        check(len(denied)<=64)
        return self.epoch,tuple(profile_ids),frozenset(denied)


class Guarded(Probe):
    def __init__(self,root):
        super().__init__(root)
        self.owner=FixtureOwner()
        self.stale=False
        self.original=None

    def binding(self):
        check(not self.stale)
        try:
            bound=super().binding()
            manifest=self.owner.capture(self.root,bound.root_identity[0])
            if self.original is None:
                self.original=(bound.policy,manifest)
            check(self.original==(bound.policy,manifest))
            return bound
        except Exception:
            self.stale=True
            raise ValueError('unavailable') from None

    def exclusions(self):
        return self.original[1][2]

    def policy_change(self, action):
        with self.access.lock,self.scope.lock:
            self.owner.epoch+=1
            action()
