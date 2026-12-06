"""Independent adaptive in-flight windows, without changing model requests.

Only completed new valid cells grow the window. Observable failed cells reduce
it; transport retries swallowed inside a provider client are not observable.
Already-running requests are allowed to finish when a window shrinks. No tasks
beyond the current window are submitted to the executor's internal queue.
"""
from concurrent.futures import ThreadPoolExecutor, FIRST_COMPLETED, wait
from dataclasses import dataclass
import math
import time


@dataclass(frozen=True)
class TaskOutcome:
    needs_retry: bool = False
    new_success: bool = False
    reduce_concurrency: bool = False
    fatal: bool = False


@dataclass(frozen=True)
class AdaptivePlan:
    initial: int
    maximum: int
    minimum: int
    increase_after_successes: int
    increase_step: int
    cooldown_seconds: float


def plans(config, platforms):
    options = config.get('collect_adaptive')
    if options is None:
        return None
    if not isinstance(options, dict) or type(options.get('enabled', False)) is not bool:
        raise ValueError('collect_adaptive must be an object with a boolean enabled field')
    if not options.get('enabled', False):
        return None
    caps, initials = config.get('collect_workers_by_platform'), options.get('initial_workers_by_platform')
    tags = {p['tag'] for p in platforms}
    if not isinstance(caps, dict) or not isinstance(initials, dict) or set(caps) != tags or set(initials) != tags:
        raise ValueError('Adaptive caps and initial worker maps must exactly cover configured platforms')
    values = {name: options.get(name, default) for name, default in
              [('min_workers', 2), ('increase_after_successes', 4), ('increase_step', 2)]}
    if any(type(value) is not int or value < 1 for value in values.values()):
        raise ValueError('Adaptive min_workers, increase_after_successes and increase_step must be positive integers')
    cooldown = options.get('cooldown_seconds', 2)
    if isinstance(cooldown, bool) or not isinstance(cooldown, (int, float)) or not math.isfinite(cooldown) or not 0 <= cooldown <= 30:
        raise ValueError('Adaptive cooldown_seconds must be finite and between 0 and 30')
    result = {}
    for tag in tags:
        maximum, initial = caps[tag], initials[tag]
        if type(maximum) is not int or type(initial) is not int or not values['min_workers'] <= initial <= maximum:
            raise ValueError(f'Adaptive workers require min <= initial <= cap for {tag}')
        result[tag] = AdaptivePlan(initial=initial, maximum=maximum,
            minimum=values['min_workers'], increase_after_successes=values['increase_after_successes'],
            increase_step=values['increase_step'], cooldown_seconds=float(cooldown))
    return result


class Controller:
    """One controller per platform; reused across first pass and retry wave."""
    def __init__(self, plan, clock=time.monotonic):
        self.plan, self.clock = plan, clock
        self.window = plan.initial
        self.successes = 0
        self.cooldown_until = 0.0
        self.halted = False

    def cooling(self):
        return max(0.0, self.cooldown_until - self.clock())

    def observe(self, outcome):
        if outcome.fatal:
            self.halted = True
            return 'fatal'
        if outcome.reduce_concurrency:
            self.window = max(self.plan.minimum, self.window // 2)
            self.successes = 0
            self.cooldown_until = max(self.cooldown_until, self.clock() + self.plan.cooldown_seconds)
            return 'decrease'
        if outcome.new_success and not self.cooling() and not self.halted:
            self.successes += 1
            if self.successes >= self.plan.increase_after_successes:
                self.successes = 0
                previous = self.window
                self.window = min(self.plan.maximum, self.window + self.plan.increase_step)
                return 'increase' if self.window != previous else None
        return None


def run_wave(tasks, worker, controller, event=lambda value: None):
    """Submit a sliding window and return completed task/outcome pairs in order.

    A lowered window limits new submissions, without cancelling valid in-flight
    requests. The calling supervisor handles cross-platform fatal termination.
    Even without that supervisor, a fatal stops this platform's new submissions.
    """
    tasks = list(tasks)
    cursor, active, outcomes, peak = 0, {}, {}, 0
    event({'event': 'start', 'window': controller.window, 'cap': controller.plan.maximum,
           'tasks': len(tasks)})
    with ThreadPoolExecutor(max_workers=controller.plan.maximum) as pool:
        while active or (cursor < len(tasks) and not controller.halted):
            if not controller.halted and not controller.cooling():
                while cursor < len(tasks) and len(active) < controller.window:
                    future = pool.submit(worker, tasks[cursor])
                    active[future] = cursor
                    cursor += 1
                    peak = max(peak, len(active))
            if not active:
                if controller.halted or cursor >= len(tasks):
                    break
                time.sleep(controller.cooling())
                continue
            cooldown = controller.cooling()
            done, _ = wait(active, timeout=cooldown or None, return_when=FIRST_COMPLETED)
            # Apply any simultaneous failures before successes. Successes already
            # in flight cannot immediately undo a newly observed failure.
            completed = [(future, future.result()) for future in done]
            completed.sort(key=lambda item: not (item[1].reduce_concurrency or item[1].fatal))
            for future, outcome in completed:
                index = active.pop(future)
                outcomes[index] = outcome
                change = controller.observe(outcome)
                if change:
                    event({'event': change, 'window': controller.window,
                           'cap': controller.plan.maximum, 'inflight': len(active),
                           'cooldown_seconds': controller.cooling()})
    event({'event': 'complete', 'window': controller.window, 'cap': controller.plan.maximum,
           'peak_inflight': peak, 'submitted': cursor, 'completed': len(outcomes),
           'halted': controller.halted})
    return [(tasks[index], outcomes[index]) for index in sorted(outcomes)]
