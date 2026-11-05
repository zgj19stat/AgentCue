"""Two explicit axes for saved terminal events, without runtime side effects."""

def terminal_axes(closures):
    """Closures must be in event order, each with turn_id and terminal state.

    An INVALID after the nth valid close cannot retrospectively add a result
    to checkpoint n. Its retained result first appears at the next valid close.
    Trailing INVALIDs have no later checkpoint and belong only to the terminal
    outcome. Actual attempt indices are always retained.
    """
    total=sum(x['state']=='COMMITTED' for x in closures)
    valid=0;out={}
    for index,row in enumerate(closures,1):
        if row['state'] not in ('COMMITTED','INVALID') or row['turn_id'] in out:
            raise ValueError('INVALID_TERMINAL_AXIS')
        valid+=row['state']=='COMMITTED'
        credit=valid if row['state']=='COMMITTED' else valid+1
        out[row['turn_id']]={'attempt_index':index,'valid_completed_at_close':valid,
                            'first_valid_checkpoint':credit if credit<=total else None}
    return out,total
