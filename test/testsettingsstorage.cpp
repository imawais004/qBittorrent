/*
 * Bittorrent Client using Qt and libtorrent.
 *
 * This program is free software; you can redistribute it and/or
 * modify it under the terms of the GNU General Public License
 * as published by the Free Software Foundation; either version 2
 * of the License, or (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program; if not, write to the Free Software
 * Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston, MA  02110-1301, USA.
 *
 * In addition, as a special exception, the copyright holders give permission to
 * link this program with the OpenSSL project's "OpenSSL" library (or with
 * modified versions of it that use the same license as the "OpenSSL" library),
 * and distribute the linked executables. You must obey the GNU General Public
 * License in all respects for all of the code used other than "OpenSSL".  If you
 * modify file(s), you may extend this exception to your version of the file(s),
 * but you are not obligated to do so. If you do not wish to do so, delete this
 * exception statement from your version.
 */

#include <QByteArray>
#include <QFile>
#include <QObject>
#include <QTemporaryDir>
#include <QTest>

#include "base/global.h"
#include "base/logger.h"
#include "base/path.h"
#include "base/profile.h"
#include "base/settingsstorage.h"
#include "base/utils/fs.h"
#include "base/utils/io.h"

class TestSettingsStorage final : public QObject
{
    Q_OBJECT
    Q_DISABLE_COPY_MOVE(TestSettingsStorage)

public:
    TestSettingsStorage() = default;

private slots:
    void testFailedSaveKeepsOnlyCopy() const
    {
        const QTemporaryDir profileDir;
        QVERIFY(profileDir.isValid());

        Logger::initInstance();
        Profile::initInstance(Path(profileDir.path()), {}, false);
        const Path configPath {Profile::instance()->applicationSettings(u"qBittorrent"_s)->fileName()};
        const Path newConfigPath {Profile::instance()->applicationSettings(u"qBittorrent_new"_s)->fileName()};

        SettingsStorage::initInstance();
        auto *settingsStorage = SettingsStorage::instance();
        settingsStorage->storeValue(u"Test/Key"_s, 1);
        QVERIFY(settingsStorage->save());

        // Previous save removed the config file but failed to rename the "_new" file
        QVERIFY(Utils::Fs::renameFile(configPath, newConfigPath));
        const QByteArray savedData = Utils::IO::readFile(newConfigPath, -1).value_or(QByteArray());
        QVERIFY(savedData.contains("Key=1"));

        // Make the next save fail
        QVERIFY(QFile::setPermissions(newConfigPath.data(), QFile::ReadOwner));
        if (Utils::Fs::isWritable(newConfigPath))
            QSKIP("File permissions have no effect, probably running as root.");

        settingsStorage->storeValue(u"Test/Key"_s, 2);
        QVERIFY(!settingsStorage->save());
        QCOMPARE(Utils::IO::readFile(newConfigPath, -1).value_or(QByteArray()), savedData);

        SettingsStorage::freeInstance();
        Profile::freeInstance();
        Logger::freeInstance();
    }
};

QTEST_GUILESS_MAIN(TestSettingsStorage)
#include "testsettingsstorage.moc"
