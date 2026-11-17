"""Declare current private-zero ABI without changing frozen CPU execution.

Only two assertions and their PARK precondition change. No emulated register,
memory, PC, flags or peripheral effects are repaired. Historical fixtures keep
their R1 contract; current WdtFixture explicitly declares R17 or R29.
"""
import inspect
import textwrap


def configure(*devices):
    for device in devices:
        cls=next(base for base in device.__mro__ if base.__name__=='StrictSPMCore')
        if getattr(cls,'_power_abi_configured',False):continue
        source=textwrap.dedent(inspect.getsource(cls.step))
        assert source.count('self.r[1] == 0')==2
        assert source.count('if self.pc in self._zero_boundaries:')==1
        source=source.replace('self.r[1] == 0',"self.r[getattr(self,'zero_register',1)] == 0")
        source=source.replace('if self.pc in self._zero_boundaries:',
            "if self.pc in self._zero_boundaries and getattr(self,'zero_boundary_active',lambda:True)():")
        source=source.replace('super().step()','super(StrictSPMCore,self).step()')
        scope=dict(cls.step.__globals__,StrictSPMCore=cls)
        exec(compile(source,'<declared power-entry ABI assertions>','exec'),scope)
        cls.step=scope['step'];cls._power_abi_configured=True
