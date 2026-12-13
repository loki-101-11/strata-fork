"""Apply the pinned upstream splitter as byte ranges while reading the original GGUF."""
import dataclasses
import sys

import iq_pack
from qwen4_split_gguf import merged_splits


class View(iq_pack.G.GGUFFile):
    def __init__(self, path):
        super().__init__(path)
        splits = merged_splits(self.metadata)
        view = []
        for t in self.tensors:
            if t.name not in splits:
                view.append(t)
                continue
            stride, remainder = divmod(t.expected_bytes(),t.shape[1])
            assert remainder == 0 and len(t.shape)==2
            ranges = splits[t.name]
            assert ranges[0][1]==0 and ranges[-1][2]==t.shape[1] and ranges[0][2]==ranges[1][1]
            for name,start,end in ranges:
                view.append(dataclasses.replace(t,name=name,shape=[t.shape[0],end-start],
                                                offset=t.offset+start*stride))
        assert len(view)==len(self.tensors)+140
        self.tensors=view


if __name__ == "__main__":
    iq_pack.G.GGUFFile = View
    sys.exit(iq_pack.main())
