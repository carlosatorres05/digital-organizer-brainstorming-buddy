"""A local calendar file, not a remote notification or a publication."""
from datetime import timedelta, timezone


def text(value):
    value = "".join(c for c in str(value) if c in "\n\t" or ord(c)>=32).replace("\r","")
    return value.replace("\\","\\\\").replace("\n","\\n").replace(",","\\,").replace(";","\\;")


def fold(line):
    lines, part, size = [], "", 0
    for char in line:
        count = len(char.encode("utf-8"))
        if size+count>75:
            lines.append(part)
            part, size = " ", 1
        part += char
        size += count
    return "\r\n".join([*lines,part])


def calendar(schedule, title, now):
    from workbench.post_schedule import stamp
    when = stamp(schedule["scheduled_at"])
    if schedule["status"]!="scheduled" or when is None or when<=now:
        raise ValueError("Primero elige y confirma un nuevo horario para este post.")
    utc = lambda moment: moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR","VERSION:2.0","PRODID:-//DOBBY//Post reminder//ES","CALSCALE:GREGORIAN","METHOD:PUBLISH",
             "BEGIN:VEVENT","UID:dobby-"+text(schedule["draft_id"])+"@local",
             "DTSTAMP:"+utc(now),"DTSTART:"+utc(when),"DTEND:"+utc(when+timedelta(minutes=5)),
             "SUMMARY:"+text("DOBBY · revisar publicación: "+title[:140]),
             "DESCRIPTION:"+text("Revisa el post programado en DOBBY. La computadora debe estar encendida. Este recordatorio no confirma que se haya publicado."),
             "BEGIN:VALARM","TRIGGER:-PT15M","ACTION:DISPLAY","DESCRIPTION:Revisar el post programado en DOBBY",
             "END:VALARM","END:VEVENT","END:VCALENDAR"]
    return {"filename":"dobby-recordatorio.ics","calendar":"\r\n".join(fold(line) for line in lines)+"\r\n"}
