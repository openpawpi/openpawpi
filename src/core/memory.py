"""
记忆系统 - 持久化存储和检索
"""
from contextlib import closing
import json
import sqlite3
import uuid
from datetime import datetime
from dataclasses import dataclass, asdict
from enum import Enum
from typing import List, Optional
from pathlib import Path


class MemoryType(Enum):
    FACT = "fact"           # 事实：主人喜欢科技
    EVENT = "event"         # 事件：今天和主人玩了球
    PREFERENCE = "preference"  # 偏好：小朋友喜欢恐龙
    INTERACTION = "interaction"  # 互动：我们聊过什么


@dataclass
class Memory:
    """记忆条目"""
    id: str
    type: MemoryType
    content: str
    person: Optional[str]  # 关于谁
    importance: int  # 1-10
    created_at: datetime
    last_accessed: datetime

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "type": self.type.value,
            "content": self.content,
            "person": self.person,
            "importance": self.importance,
            "created_at": self.created_at.isoformat(),
            "last_accessed": self.last_accessed.isoformat()
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Memory":
        return cls(
            id=data["id"],
            type=MemoryType(data["type"]),
            content=data["content"],
            person=data.get("person"),
            importance=data["importance"],
            created_at=datetime.fromisoformat(data["created_at"]),
            last_accessed=datetime.fromisoformat(data["last_accessed"])
        )


class MemorySystem:
    """记忆系统"""

    def __init__(self, db_path: str = "data/memory.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self):
        """初始化数据库"""
        with closing(self._get_conn()) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    type TEXT NOT NULL,
                    content TEXT NOT NULL,
                    person TEXT,
                    importance INTEGER DEFAULT 5,
                    created_at TEXT NOT NULL,
                    last_accessed TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_person ON memories(person)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_content ON memories(content)
            """)
            conn.commit()

    def _get_conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def remember(
        self,
        content: str,
        memory_type: MemoryType = MemoryType.FACT,
        person: Optional[str] = None,
        importance: int = 5
    ) -> Memory:
        """记住一条信息"""
        now = datetime.now()
        memory = Memory(
            id=str(uuid.uuid4())[:8],
            type=memory_type,
            content=content,
            person=person,
            importance=importance,
            created_at=now,
            last_accessed=now
        )

        with closing(self._get_conn()) as conn:
            conn.execute(
                """INSERT INTO memories VALUES (?,?,?,?,?,?,?)""",
                (
                    memory.id,
                    memory.type.value,
                    memory.content,
                    memory.person,
                    memory.importance,
                    memory.created_at.isoformat(),
                    memory.last_accessed.isoformat()
                )
            )
            conn.commit()

        return memory

    def recall(self, query: str, limit: int = 5) -> List[Memory]:
        """搜索相关记忆"""
        with closing(self._get_conn()) as conn:
            cursor = conn.execute(
                """SELECT * FROM memories
                   WHERE content LIKE ?
                   ORDER BY importance DESC, last_accessed DESC
                   LIMIT ?""",
                (f"%{query}%", limit)
            )

            memories = []
            for row in cursor.fetchall():
                memories.append(self._row_to_memory(row))

            # 更新访问时间
            for m in memories:
                conn.execute(
                    "UPDATE memories SET last_accessed = ? WHERE id = ?",
                    (datetime.now().isoformat(), m.id)
                )
            conn.commit()

        return memories

    def get_person_memories(self, person: str, limit: int = 10) -> List[Memory]:
        """获取关于某人的所有记忆"""
        with closing(self._get_conn()) as conn:
            cursor = conn.execute(
                """SELECT * FROM memories
                   WHERE person = ?
                   ORDER BY importance DESC, created_at DESC
                   LIMIT ?""",
                (person, limit)
            )
            return [self._row_to_memory(row) for row in cursor.fetchall()]

    def get_all_memories(self, limit: int = 50) -> List[Memory]:
        """获取所有记忆"""
        with closing(self._get_conn()) as conn:
            cursor = conn.execute(
                """SELECT * FROM memories
                   ORDER BY created_at DESC
                   LIMIT ?""",
                (limit,)
            )
            return [self._row_to_memory(row) for row in cursor.fetchall()]

    def forget(self, memory_id: str):
        """忘记一条记忆"""
        with closing(self._get_conn()) as conn:
            conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
            conn.commit()

    def _row_to_memory(self, row: tuple) -> Memory:
        return Memory(
            id=row[0],
            type=MemoryType(row[1]),
            content=row[2],
            person=row[3],
            importance=row[4],
            created_at=datetime.fromisoformat(row[5]),
            last_accessed=datetime.fromisoformat(row[6])
        )

    def export_memories(self, filepath: str):
        """导出记忆到 JSON"""
        memories = self.get_all_memories(limit=1000)
        data = [m.to_dict() for m in memories]
        with open(filepath, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    def import_memories(self, filepath: str):
        """从 JSON 导入记忆"""
        with open(filepath, 'r', encoding='utf-8') as f:
            data = json.load(f)

        with closing(self._get_conn()) as conn:
            with conn:
                for item in data:
                    memory = Memory.from_dict(item)
                    conn.execute(
                        """INSERT OR REPLACE INTO memories VALUES (?,?,?,?,?,?,?)""",
                        (
                            memory.id,
                            memory.type.value,
                            memory.content,
                            memory.person,
                            memory.importance,
                            memory.created_at.isoformat(),
                            memory.last_accessed.isoformat()
                        )
                    )
