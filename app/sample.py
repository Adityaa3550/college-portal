"""Invented events, students and results for trying the site. Never real people: every email ends in
example.com and every roll number starts with SAMPLE. `remove` takes all of it out again."""
import random
import sys
from datetime import datetime, time, timedelta
from functools import cache
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from .config import get_settings
from .models import (Category, DataImport, Event, Feedback, Organiser, Participant, Photo, Registration, Result)
from .services import images
from .services.accounts import record
from .security import utcnow
from .web import today

NAME, KEY = "Sample data", "sample-"
PICTURES = Path(__file__).parent / "sample_images"

ORGANISERS = {
    "sms": ("School of Management Sciences", "school", ""),
    "sahss": ("School of Arts, Humanities & Social Sciences", "school", ""),
    "sbs": ("School of Biosciences", "school", ""),
    "slgpp": ("School of Law, Governance & Public Policy", "school", ""),
    "smns": ("School of Mathematics & Natural Sciences", "school", ""),
    "soe": ("School of Engineering", "school", ""),
    "coding-club": ("Coding Club", "club", "Hackathons, code sprints and weekly problem-solving for every level."),
    "robotics-club": ("Robotics Club", "club", "Students who build, race and occasionally repair robots."),
    "music-dance-club": ("Music and Dance Club", "club", "Concerts, open mics and dance nights through the year."),
    "photography-club": ("Photography Club", "club", "Photo walks, exhibitions and the people behind the event pictures."),
    "literary-club": ("Literary and Debating Society", "club", "Debates, book fairs and film evenings."),
    "sports-council": ("Sports Council", "club", "Inter-school leagues, tournaments and fitness sessions."),
    "e-cell": ("Entrepreneurship Cell", "club", "Helping students turn ideas into working businesses."),
    "student-affairs": ("Office of Student Affairs", "student_affairs", "Orientation, wellbeing and community service."),
}
CATEGORIES = {"tech": "Tech", "cultural": "Cultural", "workshop": "Workshop", "business": "Business",
              "sports": "Sports", "design": "Design", "community": "Community"}

# title, category, organiser, picture, venue, days from today, start hour, hours, seats, share filled, competition, text
EVENTS = [
    ("Freshers' Welcome Night", "community", "student-affairs", "stage", "Main Auditorium", -172, 18, 3, 220, .93, 0,
     "Music, club introductions and a first chance to meet your seniors. Every first-year student is welcome."),
    ("DNA and Microscopy Lab", "workshop", "sbs", "dna", "Biosciences Lab 2", -158, 10, 4, 40, 1, 0,
     "Extract DNA from a strawberry, then look at your own slides under the microscope. Lab coats are provided."),
    ("Monsoon Football Cup", "sports", "sports-council", "football", "Main Ground", -143, 8, 9, 120, .88, 1,
     "Seven-a-side knockout football, rain or shine. Every school enters at least one team."),
    ("Inter-School Debate", "cultural", "literary-club", "podium", "Seminar Hall", -127, 14, 3, 80, .74, 1,
     "Two speakers, one motion and three minutes each. The audience votes for the best speaker."),
    ("Code Sprint", "tech", "coding-club", "laptop", "Computer Centre", -112, 9, 8, 150, .95, 1,
     "Eight hours of programming problems, from friendly to fiendish. Work alone or in pairs."),
    ("Moot Court Masterclass", "workshop", "slgpp", "gavel", "Moot Court Hall", -98, 11, 3, 60, .7, 0,
     "Build an argument, face the bench and hear feedback from practising advocates."),
    ("Navratri Dance Night", "cultural", "music-dance-club", "dance", "Open Air Theatre", -84, 19, 4, 240, .97, 0,
     "Garba and dandiya under the lights. Beginners can join the practice circle in the first half hour."),
    ("Startup Pitch Day", "business", "e-cell", "rocket", "Innovation Hub", -70, 10, 6, 100, .82, 1,
     "Five minutes to pitch, five for questions. The judges look for a clear problem and a first customer."),
    ("Data and Maths Challenge", "tech", "smns", "curves", "Mathematics Block", -57, 10, 4, 90, .68, 1,
     "Puzzles in probability, patterns and data. Bring a pencil; calculators are provided."),
    ("Photo Walk and Exhibition", "design", "photography-club", "camera", "Central Lawns", -45, 7, 5, 60, .85, 1,
     "Walk the campus at sunrise, choose your best three pictures and see them on display by noon."),
    ("Robo Race", "tech", "robotics-club", "robot", "Engineering Block", -33, 11, 5, 120, .9, 1,
     "Student-built robots race through ramps, tight corners and one very narrow bridge."),
    ("Campus Tree Plantation", "community", "student-affairs", "tree", "North Gate Gardens", -27, 8, 3, 100, .61, 0,
     "Plant a tree and adopt it for the year. Tools, gloves and breakfast are provided."),
    ("Inter-School Cricket", "sports", "sports-council", "cricket", "Main Ground", -21, 9, 8, 160, .79, 1,
     "Ten overs a side, with a final under floodlights."),
    ("Winter Concert", "cultural", "music-dance-club", "guitar", "Open Air Theatre", -10, 18, 3, 260, .96, 0,
     "Student bands, a string quartet and a closing singalong. Bring something warm to wear."),
    ("Winter Book Fair", "cultural", "literary-club", "books", "Library Forecourt", -1, 10, 80, 200, .42, 0,
     "Second-hand books, new releases and a swap shelf. Bring one you've finished and take one you haven't."),
    ("Open Mic Night", "cultural", "music-dance-club", "mic", "Student Lounge", 2, 18, 3, 90, .72, 0,
     "Songs, poems and stand-up. Sign up at the door for a five-minute slot, or come to listen."),
    ("AI in Practice", "workshop", "soe", "neural", "Computer Centre", 4, 10, 5, 45, 1.2, 0,
     "Train a small image classifier and learn where models go wrong. Bring a laptop; no experience needed."),
    ("Hack the Campus", "tech", "coding-club", "laptop", "Innovation Hub", 9, 9, 33, 200, .77, 1,
     "Two days to build something that makes campus life easier. Mentors, meals and beanbags are included."),
    ("Blood Donation Camp", "community", "student-affairs", "blood", "Health Centre", 12, 9, 6, 150, .38, 0,
     "One donation can help up to three people. A doctor checks every donor first."),
    ("UI Design Jam", "design", "sahss", "palette", "Design Studio", 15, 10, 6, 50, .66, 1,
     "Redesign one everyday campus form so that anyone can fill it in without help."),
    ("Kite Festival", "cultural", "student-affairs", "kite", "Main Ground", 5, 15, 3, 200, 0, 0,
     "Cancelled because of the wind forecast. A new date will be announced."),
    ("Basketball League", "sports", "sports-council", "basketball", "Indoor Stadium", 18, 16, 4, 96, .56, 1,
     "Opening night of the inter-school league, with four games back to back."),
    ("Money and Investing Basics", "business", "sms", "coins", "Management Block 101", 21, 14, 2, 80, .49, 0,
     "Budgets, compound interest and reading a balance sheet, explained without jargon."),
    ("Student Film Festival", "cultural", "literary-club", "clapper", "Main Auditorium", 25, 17, 4, 220, .35, 1,
     "Short films made by students this year, followed by a question and answer session with the directors."),
    ("Science Exhibition", "workshop", "sbs", "flask", "Biosciences Atrium", 30, 10, 6, 180, .27, 0,
     "Hands-on experiments from every science department. Younger brothers and sisters are welcome."),
    ("Alumni Networking Evening", "business", "sms", "city", "Convention Centre", 37, 18, 3, 120, .31, 0,
     "Meet graduates working in technology, finance, law and public service."),
] + [("Morning Yoga", "sports", "student-affairs", "yoga", "Central Lawns", day, 6, 1, 40, share, 0,
      "An easy hour of stretching and breathing to start the day. Mats are provided.")
     for day, share in ((-22, .6), (-15, .7), (-8, .78), (-1, .85), (6, .8), (13, .45), (20, .25))]
FEATURED = {"Hack the Campus", "Open Mic Night", "AI in Practice", "Student Film Festival"}
# For events that were here before, chosen by a word in the title.
OLDER = {"tech fest": "robot-tech", "cultural": "stage-cultural", "ai ": "neural-workshop",
         "entrepreneur": "rocket-business", "sports": "track-sports", "design": "palette-design"}
WORDS = {"stage": "performers on a lit stage", "dna": "a DNA strand", "football": "a football in front of a goal",
         "podium": "two speakers debating", "laptop": "a laptop showing code", "gavel": "a gavel and scales",
         "dance": "three dancers under lanterns", "rocket": "a rocket taking off", "curves": "a rising chart",
         "camera": "a camera and printed photos", "robot": "a friendly robot", "tree": "people planting a tree",
         "cricket": "a cricket bat, ball and stumps", "guitar": "a guitar in front of a crowd",
         "books": "a stack of books", "mic": "a microphone on a stage", "neural": "a network of connected points",
         "blood": "a blood drop with a heart", "palette": "a paint palette and brush", "kite": "kites in the sky",
         "basketball": "a player at a basketball hoop", "coins": "growing stacks of coins",
         "clapper": "a film clapperboard", "flask": "three bubbling flasks", "city": "people in front of a skyline",
         "yoga": "a person meditating at sunrise", "track": "runners crossing a finish line",
         "crowd": "a cheering crowd", "trophy": "a golden trophy", "audience": "an audience watching a talk",
         "group": "a group of students celebrating"}
CAPTIONS = {"crowd": "The crowd", "trophy": "The prize", "audience": "A full room", "group": "Celebrating together"}

# department: (students, categories they like most)
DEPARTMENTS = {"CSE": (62, "tech design"), "ECE": (38, "tech workshop"), "MECH": (30, "sports tech"),
               "MBA": (30, "business cultural"), "BCA": (26, "tech cultural"), "CIVIL": (20, "sports community"),
               "DESIGN": (22, "design cultural"), "LAW": (20, "workshop cultural"),
               "BIOTECH": (22, "workshop community"), "MATHS": (18, "tech business")}
FIRST = ("Aarav Aditi Akash Ananya Arjun Bhavna Chetan Deepa Dev Diya Farhan Gauri Harsh Isha Ishaan Jaya Kabir Kavya "
         "Kiran Lakshmi Manav Meera Mohit Naina Neha Nikhil Pooja Pranav Priya Rahul Riya Rohan Sana Sanjay Shreya "
         "Siddharth Sneha Tanvi Varun Vikram Yash Zara").split()
LAST = ("Agarwal Bansal Bhat Chauhan Das Desai Fernandes Ghosh Gupta Iyer Jain Joshi Kapoor Khan Kulkarni Kumar Menon "
        "Mehta Nair Patel Pillai Rao Reddy Saxena Sharma Shetty Singh Thomas Varma Yadav").split()
COMMENTS = {5: ("Best event this term.", "Well organised, and great fun.", "Please run this again."),
            4: ("Really good. A little more time would help.", "Enjoyed it and learned a lot."),
            3: ("Good, but it started late.", "The hall was too crowded."), 2: ("Hard to hear from the back.",),
            1: ("It wasn't what I expected.",)}


@cache
def _prepared(file: str):
    return images.prepare((PICTURES / f"{file}.webp").read_bytes())


def _picture(db: Session, event: Event, file: str, kind: str = "poster", position: int = 0) -> None:
    full, thumb, width, height = _prepared(file)
    key, url, thumb_url = images.store(full, thumb, KEY)
    motif = file.split("-")[0]
    db.add(Photo(event_id=event.id, kind=kind, storage_key=key, url=url, thumb_url=thumb_url, width=width,
                 height=height, alt_text=f"Illustration of {WORDS[motif]}", position=position,
                 caption=CAPTIONS[motif] if kind == "gallery" else "", is_cover=kind == "gallery" and position == 0,
                 created_at=min(event.ends_at, utcnow())))


def find(db: Session) -> DataImport | None:
    return db.scalar(select(DataImport).where(DataImport.filename == NAME))


def _allowed() -> None:
    if get_settings().production and get_settings().sample_data not in ("yes", "no"):
        sys.exit("On the live site, sample data is controlled by the SAMPLE_DATA setting. Nothing changed.")


def add(db: Session) -> str:
    _allowed()
    if find(db):
        sys.exit("The sample data is already here. Remove it first to start again.")
    rng, zone, now = random.Random(2026), ZoneInfo(get_settings().timezone), datetime.now(ZoneInfo("UTC"))
    # Marked "undone" so that the Excel import pages never offer to undo it.
    batch = DataImport(filename=NAME, file_hash=KEY, status="undone")
    db.add(batch)
    organisers = {o.slug: o for o in db.scalars(select(Organiser))}
    names = {o.name for o in organisers.values()}
    categories = {c.slug: c for c in db.scalars(select(Category))}
    for slug, (name, kind, text) in ORGANISERS.items():
        if slug not in organisers and name not in names:
            db.add(o := Organiser(slug=slug, name=name, kind=kind, description=text))
            organisers[slug] = o
    for slug, name in CATEGORIES.items():
        if slug not in categories:
            db.add(c := Category(slug=slug, name=name))
            categories[slug] = c
    db.flush()

    for event in db.scalars(select(Event).where(~Event.poster.has())).all():
        if file := next((f for word, f in OLDER.items() if word in event.title.lower()), None):
            _picture(db, event, file)

    people, likes, used = [], {}, set()
    for department, (size, liked) in DEPARTMENTS.items():
        for _ in range(size):
            while (name := f"{rng.choice(FIRST)} {rng.choice(LAST)}") in used:
                pass
            used.add(name)
            n = len(people) + 1
            person = Participant(roll_number=f"SAMPLE-{n:03}", full_name=name, email=f"student{n:03}@example.com",
                                 department=department, year_of_study=str(rng.choices((1, 2, 3, 4), (4, 4, 3, 2))[0]),
                                 import_id=batch.id)
            people.append(person)
            likes[id(person)] = (liked.split(), rng.uniform(.4, 1.6))  # some join much more than others
    db.add_all(people)

    first, rated = today(), []
    for title, category, organiser, motif, venue, day, hour, hours, seats, share, competition, text in EVENTS:
        start = datetime.combine(first + timedelta(days=day), time(hour), zone)
        end = start + timedelta(hours=hours)
        series = title if title == "Morning Yoga" else ""
        over = end < now
        event = Event(
            slug=f"sample-{title.lower().replace(chr(39), '').replace(' ', '-')}{f'-{start:%Y-%m-%d}' if series else ''}",
            title=title, description=text, category=categories[category],
            organiser=organisers.get(organiser), venue=venue, starts_at=start, ends_at=end, capacity=seats,
            is_competition=bool(competition), series=series, is_featured=title in FEATURED, import_id=batch.id,
            status="cancelled" if title == "Kite Festival" else "completed" if over else "published")
        db.add(event)
        db.flush()
        _picture(db, event, f"{motif}-{category}")
        if over and not series:
            shots = ["group", "crowd"]
            if category in ("tech", "workshop", "business", "design"):  # events with talks
                shots.insert(1, "audience")
            if competition:
                shots.insert(1, "trophy")
            turn = len(rated) % len(shots)  # so that album covers differ
            for n, shot in enumerate(shots[turn:] + shots[:turn]):
                _picture(db, event, f"{shot}-{category}", "gallery", n)
        # Weighted draw without repeats: people lean towards what their department likes.
        weight = lambda p: likes[id(p)][1] * (2.6 if category in likes[id(p)][0] else 1)
        wanted = min(len(people), round(seats * share))
        joined = sorted(people, key=lambda p: rng.random() ** (1 / weight(p)), reverse=True)[:wanted]
        opened, closed = start - timedelta(days=28), min(start, now)
        opened = min(opened, closed - timedelta(days=5))
        times = sorted(opened + (closed - opened) * rng.random() ** .7 for _ in joined)
        turnout, quality = rng.uniform(.7, .93), rng.uniform(3.7, 4.6)
        came = []
        for n, (person, when) in enumerate(zip(joined, times)):
            status = "waitlisted" if n >= seats else "cancelled" if n < seats * .9 and share < 1 and rng.random() < .04 \
                else "confirmed"
            attended = rng.random() < turnout if over and status == "confirmed" else None
            r = Registration(code=f"SMP-{rng.getrandbits(32):08X}", event_id=event.id, participant=person, status=status,
                             attended=attended, created_at=when, queued_at=when, import_id=batch.id)
            db.add(r)
            if attended:
                came.append(r)
        if not over:
            continue
        for r in came:
            if rng.random() < .4:
                rating = min(5, max(1, round(rng.gauss(quality, .8))))
                rated.append((r, rating, rng.choice(COMMENTS[rating]) if rng.random() < .35 else "",
                              min(now, end + timedelta(hours=rng.uniform(1, 60)))))
        if competition and len(came) >= 4:
            for r, (rank, award) in zip(rng.sample(came, 4), ((1, "Winner"), (2, "Runner-up"), (3, "Third place"),
                                                              (None, "Special mention"))):
                db.add(Result(registration=r, rank=rank, award=award))
    db.flush()  # gives the registrations their ids
    db.add_all(Feedback(registration_id=r.id, rating=n, comment=c, created_at=at) for r, n, c, at in rated)
    record(db, None, "sample.added", f"{len(EVENTS)} events, {len(people)} people")
    db.commit()
    return f"Added {len(EVENTS)} sample events and {len(people)} sample students."


def remove(db: Session) -> str:
    """Removes the sample events with everything attached to them, including sign-ups by real accounts."""
    _allowed()
    batch = find(db)
    if not batch:
        sys.exit("There is no sample data to remove.")
    events = select(Event.id).where(Event.import_id == batch.id)
    keys = db.scalars(select(Photo.storage_key).where(
        Photo.event_id.in_(events) | Photo.storage_key.startswith(KEY))).all()
    db.execute(delete(Photo).where(Photo.storage_key.in_(keys)))
    count = db.scalar(select(func.count()).select_from(Event).where(Event.import_id == batch.id))
    db.execute(delete(Registration).where(Registration.event_id.in_(events)))
    db.execute(delete(Event).where(Event.import_id == batch.id))
    # Keep a sample person only if someone linked them to an account or added them to another event.
    busy = Participant.user_id.is_not(None) | Participant.id.in_(select(Registration.participant_id))
    db.execute(update(Participant).where(Participant.import_id == batch.id, busy).values(import_id=None))
    db.execute(delete(Participant).where(Participant.import_id == batch.id))
    clubs = [slug for slug, o in ORGANISERS.items() if o[1] != "school"]
    db.execute(delete(Organiser).where(Organiser.slug.in_(clubs), Organiser.id.not_in(
        select(Event.organiser_id).where(Event.organiser_id.is_not(None)))))
    db.execute(delete(Category).where(Category.slug == "community", Category.id.not_in(select(Event.category_id))))
    db.delete(batch)
    record(db, None, "sample.removed", f"{count} events")
    db.commit()
    for key in keys:
        images.remove(key)
    return f"Removed {count} sample events."
