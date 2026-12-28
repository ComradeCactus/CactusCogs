from dataclasses import dataclass, field

from discord import Member


@dataclass
class VoiceInterval:
    member: Member
    channel_id: int
    started: float
    interval: float
    xp: int
    muted: bool
    muted_time: float = 0.0
    last_update: float = field(init=False)
    next_interval: float = field(init=False)
    next_xp: int = field(init=False)

    def __post_init__(self):
        self.last_update = self.started
        self.next_interval = self.interval
        self.next_xp = self.xp

    @property
    def deadline(self):
        return self.started + self.interval

    def advance(self, now):
        awards = []
        while now >= self.deadline:
            end = self.deadline
            if self.muted:
                self.muted_time += end - self.last_update
            if self.muted_time <= self.interval / 2:
                awards.append(self.xp)
            self.started = end
            self.last_update = end
            self.muted_time = 0.0
            self.interval = self.next_interval
            self.xp = self.next_xp
        if self.muted:
            self.muted_time += now - self.last_update
        self.last_update = now
        return awards
